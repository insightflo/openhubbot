// --- R3 UX Controllers (Issues #25-#29) ---
let lastRenderedRoomTimeline = [];
let lastRenderedRoomThreadIndex = null;
let lastRenderedRoomCfg = null;
let lastFilteredBoardTasks = [];
let chatFontScale = 1;

// W5: Persisted Reduced-Motion Toggle
const reducedMotionStore = createReducedMotionStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.reducedMotion');
let reducedMotionEnabled = reducedMotionStore.get();
function syncReducedMotionUi() {
 const btn = $('reducedMotionBtn'), lbl = $('reducedMotionLabel');
 if (!btn) return;
 btn.setAttribute('aria-pressed', String(reducedMotionEnabled));
 const aria = reducedMotionEnabled
  ? t('동작 줄이기 켜짐 (클릭하여 끄기)', 'Reduced motion enabled (click to disable)')
  : t('동작 줄이기 켜기', 'Enable reduced motion');
 btn.setAttribute('aria-label', aria);
 btn.title = aria;
 if (lbl) lbl.textContent = reducedMotionEnabled ? t('모션 끔', 'Still') : t('모션', 'Motion');
}
function applyReducedMotion(on, persist = true) {
 reducedMotionEnabled = Boolean(on);
 if (persist) reducedMotionStore.set(reducedMotionEnabled);
 document.documentElement.classList.toggle('reduced-motion', reducedMotionEnabled);
 syncReducedMotionUi();
}
if ($('reducedMotionBtn')) {
 $('reducedMotionBtn').addEventListener('click', () => {
  applyReducedMotion(!reducedMotionEnabled, true);
  showToast(
   reducedMotionEnabled ? t('🫧 동작 줄이기를 켰습니다', '🫧 Reduced motion enabled') : t('✨ 기본 애니메이션을 복원했습니다', '✨ Standard motion restored'),
   'success'
  );
 });
}
applyReducedMotion(reducedMotionEnabled, false);

// W1: Global Cross-Room Search Dialog (Cmd+Shift+F)
let globalSearchFilter = 'all';
let globalSearchHits = [];
let globalSearchActiveIdx = 0;
let globalSearchPrevFocus = null;
let globalSearchSuppressFocusRestore = false;

function appendHighlightedText(parent, rawText, query) {
 const segs = splitHighlightSegments(rawText, query);
 for (const seg of segs) {
  if (seg.match) {
   const mk = document.createElement('mark');
   mk.className = 'gs-mark';
   mk.textContent = seg.text;
   parent.append(mk);
  } else {
   parent.append(document.createTextNode(seg.text));
  }
 }
}
function resolveSearchMessageRoomId(msg) {
 if (!msg) return 'all';
 const explicit = text(msg.room_id).trim();
 if (explicit && explicit !== 'history') return explicit;
 const f = linkEndpointId(msg.from_id), to = linkEndpointId(msg.to_id);
 if (f && to) {
  if (isMeSender(f) && !isMeSender(to)) return 'direct:' + to;
  if (!isMeSender(f) && isMeSender(to)) return 'direct:' + f;
  if (!isMeSender(f) && !isMeSender(to)) return 'peer:' + [f, to].sort().join(':');
 }
 return 'all';
}
function collectSearchableRooms() {
 const out = [];
 const seen = new Set();
 const pinnedSet = new Set(typeof pinnedRoomsStore !== 'undefined' ? pinnedRoomsStore.list() : []);
 const pushRoom = (rawId, seed) => {
  const rid = text(rawId).trim();
  if (!rid || rid === 'history' || seen.has(rid)) return;
  seen.add(rid);
  let cfg = null;
  try { cfg = roomConfig(rid); } catch {}
  const name = text((seed && seed.name) || (cfg && cfg.name) || rid).trim() || rid;
  const members = Array.isArray(seed && seed.members) && seed.members.length
   ? seed.members
   : (cfg && Array.isArray(cfg.members) ? cfg.members : []);
  const memberAliases = members.map(id => displayName(id)).filter(Boolean);
  const kind = (seed && seed.kind)
   || (rid === 'all' ? 'all'
    : (rid.startsWith('direct:') ? 'direct'
     : (rid.startsWith('peer:') ? 'peer_pair'
      : (isTaskRoomId(rid) ? 'task' : 'group'))));
  out.push({
   id: rid,
   name,
   members,
   memberAliases,
   kind,
   pinned: pinnedSet.has(rid),
   subtitle: (seed && seed.subtitle) || '',
  });
 };
 const serverRooms = displayed && Array.isArray(displayed.rooms) ? displayed.rooms : [];
 for (const r of [...customRooms, ...serverRooms]) {
  if (!r || !r.id) continue;
  let cfg = null;
  try { cfg = roomConfig(r.id); } catch {}
  pushRoom(r.id, {
   name: (cfg && cfg.name) || r.name,
   members: (cfg && cfg.members && cfg.members.length) ? cfg.members : (Array.isArray(r.members) ? r.members : []),
   kind: isTaskRoomId(r.id) ? 'task' : 'group',
  });
 }
 for (const bot of botPeers()) {
  if (!bot || !bot.id) continue;
  const rid = 'direct:' + bot.id;
  pushRoom(rid, {
   name: peerLabel(bot),
   members: [bot.id],
   kind: 'direct',
   subtitle: text(bot.role || ''),
  });
 }
 for (const rid of roomHistoryCache.keys()) {
  if (rid && rid !== 'history' && rid !== 'all') pushRoom(rid, null);
 }
 return out;
}
function syncGlobalSearchLang() {
 const filters = $('globalSearchFilters');
 if (filters) {
  const labels = { all: ['전체', 'All'], rooms: ['대화방', 'Rooms'], messages: ['메시지', 'Messages'], tasks: ['업무', 'Tasks'], bots: ['봇', 'Bots'] };
  for (const btn of filters.querySelectorAll('button[data-gs-filter]')) {
   const pair = labels[btn.dataset.gsFilter];
   const lblEl = btn.querySelector('.gs-pill-lbl');
   if (pair && lblEl) lblEl.textContent = t(pair[0], pair[1]);
  }
 }
 if ($('globalSearchDialog') && $('globalSearchDialog').open) renderGlobalSearch();
}
function syncGlobalSearchActiveDom() {
 const list = $('globalSearchList'), input = $('globalSearchInput');
 if (!list || !input) return;
 const opts = [...list.querySelectorAll('.gs-hit')];
 if (!opts.length) {
  input.removeAttribute('aria-activedescendant');
  return;
 }
 globalSearchActiveIdx = Math.max(0, Math.min(globalSearchActiveIdx, opts.length - 1));
 opts.forEach((btn, idx) => {
  const isAct = idx === globalSearchActiveIdx;
  btn.classList.toggle('active', isAct);
  btn.setAttribute('aria-selected', String(isAct));
  if (isAct) {
   input.setAttribute('aria-activedescendant', btn.id);
   if (typeof btn.scrollIntoView === 'function') btn.scrollIntoView({ block: 'nearest' });
  }
 });
}
function jumpToGlobalSearchHit(hit) {
 if (!hit) return;
 closeGlobalSearch(false);
 if (typeof navigateToWorkspaceTarget === 'function') {
  if (hit.type === 'room') { navigateToWorkspaceTarget({ type: 'room', roomId: hit.roomId || 'direct:hubbot' }); return; }
  if (hit.type === 'messages') { navigateToWorkspaceTarget({ type: 'room', roomId: hit.roomId || 'direct:hubbot', msgId: hit.msgId }); return; }
  if (hit.type === 'tasks') { navigateToWorkspaceTarget({ type: 'task', taskId: hit.taskId }); return; }
  if (hit.type === 'bots') {
   const peer = peers().find(p => p.id === hit.peerId);
   const targetRoom = (peer && isHuman(peer)) ? 'direct:hubbot' : ((peer && isHost(peer)) ? ((hostChildren(peer.id)[0] && ('direct:' + hostChildren(peer.id)[0].id)) || 'direct:hubbot') : (hit.peerId ? ('direct:' + hit.peerId) : 'direct:hubbot'));
   navigateToWorkspaceTarget({ type: 'room', roomId: targetRoom });
   return;
  }
 }
 if (hit.type === 'room') {
  if (hit.roomId) openMessengerRoom(hit.roomId);
 } else if (hit.type === 'messages') {
  const targetRoom = hit.roomId || 'direct:hubbot';
  openMessengerRoom(targetRoom, { explicitJump: hit.msgId != null });
  if (hit.msgId != null) {
   requestAnimationFrame(() => jumpToMessageBubble(hit.msgId));
   setTimeout(() => jumpToMessageBubble(hit.msgId), 260);
  }
 } else if (hit.type === 'tasks') {
  closeMessengerIfOpenForNav();
  focusBoardTask(hit.taskId);
  requestAnimationFrame(() => openTaskInspector(hit.taskId));
 } else if (hit.type === 'bots') {
  const peer = peers().find(p => p.id === hit.peerId);
  if (peer && isHuman(peer)) openMessengerRoom('direct:hubbot');
  else if (peer && isHost(peer)) {
   const rep = hostChildren(peer.id)[0];
   openMessengerRoom(rep ? ('direct:' + rep.id) : 'direct:hubbot');
  } else if (hit.peerId) {
   openMessengerRoom('direct:' + hit.peerId);
  }
 }
}
function renderGlobalSearch() {
 const list = $('globalSearchList'), input = $('globalSearchInput'), totalEl = $('globalSearchTotal');
 if (!list || !input) return;
 const query = input.value || '';
 const allRooms = collectSearchableRooms();
 const allMsgs = collectSearchableMessages(displayed ? displayed.recent_messages : [], roomHistoryCache);
 const res = buildGlobalSearchResults({
  query,
  filter: globalSearchFilter,
  rooms: allRooms,
  messages: allMsgs,
  tasks: boardTasks(),
  peers: peers(),
  resolveName: displayName,
  resolveRoomName: rid => {
   try { return roomConfig(rid).name; } catch { return rid; }
  },
  resolveRoomId: resolveSearchMessageRoomId,
  limit: 60,
 });
 globalSearchHits = res.items;
 const filters = $('globalSearchFilters');
 if (filters) {
  for (const key of ['all', 'rooms', 'messages', 'tasks', 'bots']) {
   const cntNode = filters.querySelector('[data-gs-count="' + key + '"]');
   if (cntNode) cntNode.textContent = String(res.counts[key] || 0);
  }
  for (const btn of filters.querySelectorAll('button[data-gs-filter]')) {
   btn.setAttribute('aria-pressed', String(btn.dataset.gsFilter === globalSearchFilter));
  }
 }
 if (totalEl) totalEl.textContent = t(globalSearchHits.length + '건', globalSearchHits.length + ' results');
 list.replaceChildren();
 if (!globalSearchHits.length) {
  input.removeAttribute('aria-activedescendant');
  const box = el('div', 'empty-state');
  box.append(el('p', 'empty', query.trim()
   ? t('일치하는 대화방, 메시지, 업무, 봇이 없습니다.', 'No matching rooms, messages, tasks, or bots.')
   : t('검색어를 입력해 전체 대화방·메시지·업무·봇을 찾아보세요.', 'Type to search across rooms, messages, tasks, and bots.')));
  if (query.trim() || globalSearchFilter !== 'all') {
   const clrBtn = el('button', 'empty-state-cta', t('필터·검색어 초기화', 'Reset search & filter'));
   clrBtn.type = 'button';
   clrBtn.addEventListener('click', () => {
    input.value = '';
    globalSearchFilter = 'all';
    globalSearchActiveIdx = 0;
    renderGlobalSearch();
    input.focus();
   });
   box.append(clrBtn);
  }
  list.append(box);
  return;
 }
 globalSearchActiveIdx = Math.max(0, Math.min(globalSearchActiveIdx, globalSearchHits.length - 1));
 const typeLabels = {
  room: t('대화방', 'ROOM'),
  messages: t('메시지', 'MSG'),
  tasks: t('업무', 'TASK'),
  bots: t('봇', 'BOT'),
 };
 globalSearchHits.forEach((hit, idx) => {
  const btn = el('button', 'gs-hit' + (idx === globalSearchActiveIdx ? ' active' : ''));
  btn.type = 'button';
  btn.id = 'gsOpt-' + idx;
  btn.setAttribute('role', 'option');
  btn.setAttribute('aria-selected', String(idx === globalSearchActiveIdx));
  const badge = el('span', 'gs-hit-type', typeLabels[hit.type] || hit.type);
  const body = el('span', 'gs-hit-body');
  const titleEl = el('span', 'gs-hit-title');
  appendHighlightedText(titleEl, hit.title, query);
  body.append(titleEl);
  const subText = hit.subtitle || hit.snippet || '';
  if (subText) {
   const snipEl = el('span', 'gs-hit-snippet');
   appendHighlightedText(snipEl, subText, query);
   body.append(snipEl);
  }
  const roomKindMeta = hit.roomKind === 'task'
   ? t('주제방', 'Topic room')
   : (hit.roomKind === 'direct'
    ? '1:1'
    : (hit.roomKind === 'all' ? t('전체', 'all') : (hit.roomKind === 'group' ? t('그룹', 'group') : t('대화방', 'room'))));
  const metaTxt = hit.sentAt
   ? relative(hit.sentAt)
   : (hit.type === 'room' ? roomKindMeta : (hit.type === 'bots' ? (hit.role || 'bot') : ''));
  const metaEl = el('span', 'gs-hit-meta', metaTxt);
  btn.append(badge, body, metaEl);
  btn.addEventListener('mousemove', () => {
   if (globalSearchActiveIdx !== idx) { globalSearchActiveIdx = idx; syncGlobalSearchActiveDom(); }
  });
  btn.addEventListener('click', () => jumpToGlobalSearchHit(hit));
  list.append(btn);
 });
 syncGlobalSearchActiveDom();
}
function openGlobalSearch() {
 const dlg = $('globalSearchDialog'), input = $('globalSearchInput');
 if (!dlg || !input) return;
 if (typeof markOnboardingMilestone === 'function') markOnboardingMilestone('search');
 if (dlg.open) { input.focus(); input.select(); return; }
 globalSearchPrevFocus = document.activeElement;
 globalSearchSuppressFocusRestore = false;
 globalSearchActiveIdx = 0;
 syncGlobalSearchLang();
 renderGlobalSearch();
 dlg.showModal();
 input.focus();
 input.select();
}
function closeGlobalSearch(restoreFocus = true) {
 const dlg = $('globalSearchDialog');
 if (!dlg || !dlg.open) return;
 if (!restoreFocus) globalSearchSuppressFocusRestore = true;
 dlg.close();
}
if ($('globalSearchBtn')) $('globalSearchBtn').addEventListener('click', () => openGlobalSearch());
if ($('globalSearchClose')) $('globalSearchClose').addEventListener('click', () => closeGlobalSearch(true));
if ($('globalSearchFilters')) {
 $('globalSearchFilters').addEventListener('click', ev => {
  const btn = ev.target.closest('button[data-gs-filter]');
  if (!btn) return;
  globalSearchFilter = btn.dataset.gsFilter || 'all';
  globalSearchActiveIdx = 0;
  renderGlobalSearch();
  if ($('globalSearchInput')) $('globalSearchInput').focus();
 });
}
if ($('globalSearchInput')) {
 const globalSearchDebounce = createDebouncedInputHandler(() => {
  globalSearchActiveIdx = 0;
  renderGlobalSearch();
 }, 120);
 $('globalSearchInput').addEventListener('input', () => globalSearchDebounce.trigger(!$('globalSearchInput').value));
 $('globalSearchInput').addEventListener('keydown', event => {
  if (event.key === 'Escape') globalSearchDebounce.cancel();
  else if (event.key === 'Enter' || event.key === 'ArrowDown' || event.key === 'ArrowUp') globalSearchDebounce.flush();
  if (event.key === 'ArrowDown') {
   event.preventDefault();
   if (globalSearchHits.length) { globalSearchActiveIdx = (globalSearchActiveIdx + 1) % globalSearchHits.length; syncGlobalSearchActiveDom(); }
  } else if (event.key === 'ArrowUp') {
   event.preventDefault();
   if (globalSearchHits.length) { globalSearchActiveIdx = (globalSearchActiveIdx + globalSearchHits.length - 1) % globalSearchHits.length; syncGlobalSearchActiveDom(); }
  } else if (event.key === 'Enter' && !event.isComposing) {
   event.preventDefault();
   if (globalSearchHits[globalSearchActiveIdx]) jumpToGlobalSearchHit(globalSearchHits[globalSearchActiveIdx]);
  } else if (event.key === 'Escape') {
   event.preventDefault();
   event.stopPropagation();
   closeGlobalSearch(true);
  }
 });
}
if ($('globalSearchDialog')) {
 $('globalSearchDialog').addEventListener('click', event => { if (event.target === $('globalSearchDialog')) closeGlobalSearch(true); });
 $('globalSearchDialog').addEventListener('cancel', event => { event.preventDefault(); closeGlobalSearch(true); });
 $('globalSearchDialog').addEventListener('close', () => {
  const prev = globalSearchPrevFocus;
  const suppress = globalSearchSuppressFocusRestore;
  globalSearchPrevFocus = null;
  globalSearchSuppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}

// W2: PMS Board Analytics & Workload Summary Strip
const BOARD_ANALYTICS_STORAGE_KEY = 'peers_bridge.boardAnalyticsOpen';
const BOARD_ANALYTICS_MOBILE_STORAGE_KEY = 'peers_bridge.boardAnalyticsOpenMobile';
function readBoardAnalyticsPref() {
 try { return localStorage.getItem(BOARD_ANALYTICS_STORAGE_KEY); } catch { return null; }
}
function boardAnalyticsMobileViewport() {
 return typeof window !== 'undefined' && window.innerWidth <= 760;
}
function readBoardAnalyticsMobilePref() {
 try { return localStorage.getItem(BOARD_ANALYTICS_MOBILE_STORAGE_KEY); } catch { return null; }
}
function resolveBoardAnalyticsOpenNow(taskCount) {
 return boardAnalyticsMobileViewport() ? resolveBoardAnalyticsOpenMobile(readBoardAnalyticsMobilePref()) : resolveBoardAnalyticsOpen(readBoardAnalyticsPref(), taskCount);
}
function renderBoardAnalyticsStrip(allTasks) {
 const strip = $('boardAnalyticsStrip');
 if (!strip) return;
 const stats = computeBoardAnalytics(allTasks, displayName);
 const mobileViewport = boardAnalyticsMobileViewport();
 const isOpen = resolveBoardAnalyticsOpenNow(stats.total);
 const toggleBtn = $('boardAnalyticsToggle');
 const chev = $('boardAnalyticsChev');
 const body = $('boardAnalyticsBody');
 const meta = $('boardAnalyticsHeaderMeta');
 if (toggleBtn) toggleBtn.setAttribute('aria-expanded', String(isOpen));
 if (chev) chev.textContent = isOpen ? '▴' : '▾';
 if (body) body.hidden = !isOpen;
 if (meta) {
  meta.textContent = mobileViewport
   ? t('완료율 ' + stats.completionRate + '% · 진행 ' + stats.in_progress, stats.completionRate + '% done · Active ' + stats.in_progress)
   : t('완료율 ' + stats.completionRate + '% · 전체 ' + stats.total + '건', stats.completionRate + '% done · ' + stats.total + ' total');
 }
 if (!isOpen) return;
 const kpisEl = $('boardAnalyticsKpis');
 if (kpisEl) {
  kpisEl.replaceChildren();
  const makeKpi = (lbl, val, cls = '') => {
   const chip = el('span', 'ba-kpi' + (cls ? (' ' + cls) : ''));
   chip.append(el('span', 'ba-kpi-lbl', lbl), el('strong', 'ba-kpi-val', String(val)));
   return chip;
  };
  kpisEl.append(
   makeKpi(t('완료율', 'Completion'), stats.completionRate + '%', 'is-done'),
   makeKpi(t('대기', 'Queued'), stats.queued),
   makeKpi(t('진행 중', 'Active'), stats.in_progress, 'is-active'),
   makeKpi(t('확인 필요', 'Review'), stats.review, 'is-review'),
   makeKpi(t('완료', 'Done'), stats.done, 'is-done'),
   makeKpi(t('🔥 긴급', '🔥 High'), stats.highActiveCount, stats.highActiveCount > 0 ? 'is-high' : '')
  );
 }
 const barEl = $('boardAnalyticsBar');
 if (barEl) {
  barEl.replaceChildren();
  barEl.setAttribute('aria-label', t(
   '상태별 분포: 대기 ' + stats.queued + '건, 진행 중 ' + stats.in_progress + '건, 확인 필요 ' + stats.review + '건, 완료 ' + stats.done + '건',
   'Status distribution: ' + stats.queued + ' queued, ' + stats.in_progress + ' active, ' + stats.review + ' review, ' + stats.done + ' done'
  ));
  if (stats.total > 0) {
   for (const seg of stats.segments) {
    if (seg.count <= 0) continue;
    const segNode = el('span', 'ba-seg s-' + seg.status);
    segNode.style.flexGrow = String(seg.count);
    segNode.style.flexBasis = '0';
    segNode.title = seg.status + ': ' + seg.count + ' (' + seg.pct + '%)';
    barEl.append(segNode);
   }
  }
 }
 const legendEl = $('boardAnalyticsLegend');
 if (legendEl) {
  legendEl.replaceChildren();
  legendEl.hidden = stats.total === 0;
  if (stats.total > 0) {
   const statusLabels = {
    queued: t('대기', 'Queued'),
    in_progress: t('진행 중', 'Active'),
    review: t('확인 필요', 'Review'),
    done: t('완료', 'Done'),
   };
   for (const seg of stats.segments) {
    if (seg.count <= 0) continue;
    const legendItem = document.createElement('span');
    legendItem.className = 'ba-legend-item';
    legendItem.dataset.status = seg.status;
    const legendDot = document.createElement('span');
    legendDot.className = 'ba-legend-dot s-' + seg.status;
    legendDot.setAttribute('aria-hidden', 'true');
    const legendLabel = document.createElement('span');
    legendLabel.className = 'ba-legend-label';
    legendLabel.textContent = statusLabels[seg.status] || seg.status;
    const legendCount = document.createElement('span');
    legendCount.className = 'ba-legend-count';
    legendCount.textContent = t(seg.count + '건 · ' + seg.pct + '%', seg.count + ' · ' + seg.pct + '%');
    legendItem.append(legendDot, legendLabel, legendCount);
    legendEl.append(legendItem);
   }
  }
 }
 const wlEl = $('boardAnalyticsWorkload');
 if (wlEl) {
  wlEl.replaceChildren();
  wlEl.hidden = stats.workload.length === 0;
  for (const w of stats.workload) {
   const isSelected = boardAssigneeFilter === w.peerId && !boardUnassignedOnly;
   const loadPct = Math.round(w.ratio * 100) + '%';
   const btn = el('button', 'ba-wl-btn');
   btn.type = 'button';
   btn.dataset.workloadPeer = w.peerId;
   btn.setAttribute('aria-pressed', String(isSelected));
   btn.setAttribute('aria-label', t(
    w.label + ' 활성 업무 ' + w.activeCount + '건, 부하 ' + loadPct + ' 필터 토글',
    'Toggle filter for ' + w.label + ' (' + w.activeCount + ' active tasks, ' + loadPct + ' load)'
   ));
   const top = el('span', 'ba-wl-top');
   const ident = el('span', 'ba-wl-ident');
   ident.append(el('span', 'ba-wl-name', w.label), el('span', 'ba-wl-cnt', t(w.activeCount + '건', String(w.activeCount))));
   top.append(ident, el('span', 'ba-wl-pct', loadPct));
   const track = el('span');
   track.className = 'ba-wl-track ba-wl-segs';
   track.setAttribute('aria-hidden', 'true');
   const clampedRatio = Math.max(0, Math.min(1, w.ratio));
   const filledTicks = Math.max(1, Math.min(16, Math.round(clampedRatio * 16)));
   for (let tickIdx = 0; tickIdx < 16; tickIdx += 1) {
    const tick = document.createElement('span');
    tick.className = 'ba-wl-seg';
    if (tickIdx < filledTicks) tick.classList.add('is-on');
    track.append(tick);
   }
   btn.append(top, track);
   btn.addEventListener('click', () => {
    boardAssigneeFilter = isSelected ? '' : w.peerId;
    boardUnassignedOnly = false;
    renderBoard();
   });
   wlEl.append(btn);
  }
 }
}
if ($('boardAnalyticsToggle')) {
 $('boardAnalyticsToggle').addEventListener('click', () => {
  const allTasks = boardTasks();
  const mobileViewport = boardAnalyticsMobileViewport();
  const curOpen = resolveBoardAnalyticsOpenNow(allTasks.length);
  try { localStorage.setItem(mobileViewport ? BOARD_ANALYTICS_MOBILE_STORAGE_KEY : BOARD_ANALYTICS_STORAGE_KEY, curOpen ? '0' : '1'); } catch {}
  renderBoardAnalyticsStrip(allTasks);
 });
}

// W3: Task Board Export (Markdown / CSV / JSON)
function closeBoardExportMenu(restoreFocus = false) {
 const menu = $('boardExportMenu'), btn = $('boardExportBtn');
 if (menu) menu.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus && btn.isConnected) btn.focus();
 }
}
function openBoardExportMenu() {
 const menu = $('boardExportMenu'), btn = $('boardExportBtn');
 if (!menu || !btn) return;
 menu.hidden = false;
 btn.setAttribute('aria-expanded', 'true');
 const firstItem = menu.querySelector('button[role="menuitem"]');
 if (firstItem) firstItem.focus();
}
function downloadBoardExportFile(filename, content, mimeType) {
 const blob = new Blob([content], { type: mimeType });
 const url = URL.createObjectURL(blob);
 const a = document.createElement('a');
 a.href = url;
 a.download = filename;
 a.style.display = 'none';
 document.body.append(a);
 a.click();
 a.remove();
 setTimeout(() => { try { URL.revokeObjectURL(url); } catch {} }, 2000);
}
function currentBoardExportFilename(ext) {
 const d = new Date();
 const stamp = String(d.getFullYear()) + String(d.getMonth() + 1).padStart(2, '0') + String(d.getDate()).padStart(2, '0');
 return 'peers-tasks-' + stamp + '.' + ext;
}
if ($('boardExportBtn')) {
 $('boardExportBtn').addEventListener('click', ev => {
  ev.stopPropagation();
  const menu = $('boardExportMenu');
  if (menu && !menu.hidden) closeBoardExportMenu(false);
  else openBoardExportMenu();
 });
}
document.addEventListener('click', ev => {
 const wrap = $('boardExportWrap'), menu = $('boardExportMenu');
 if (menu && !menu.hidden && wrap && !wrap.contains(ev.target)) {
  closeBoardExportMenu(false);
 }
});
if ($('boardExportCopyMd')) {
 $('boardExportCopyMd').addEventListener('click', async () => {
  const tasks = lastFilteredBoardTasks.slice();
  const md = formatTasksAsMarkdown(tasks, { resolveName: displayName, lang });
  await copyPlainText(md);
  closeBoardExportMenu(true);
  showToast(t('📋 마크다운 복사 완료 (' + tasks.length + '건)', '📋 Copied Markdown (' + tasks.length + ' tasks)'), 'success');
 });
}
if ($('boardExportDlMd')) {
 $('boardExportDlMd').addEventListener('click', () => {
  const tasks = lastFilteredBoardTasks.slice();
  const md = formatTasksAsMarkdown(tasks, { resolveName: displayName, lang });
  downloadBoardExportFile(currentBoardExportFilename('md'), md, 'text/markdown;charset=utf-8');
  closeBoardExportMenu(true);
  showToast(t('📝 Markdown 파일 다운로드 (' + tasks.length + '건)', '📝 Downloaded Markdown (' + tasks.length + ' tasks)'), 'success');
 });
}
if ($('boardExportDlCsv')) {
 $('boardExportDlCsv').addEventListener('click', () => {
  const tasks = lastFilteredBoardTasks.slice();
  const csv = formatTasksAsCsv(tasks, { resolveName: displayName });
  downloadBoardExportFile(currentBoardExportFilename('csv'), csv, 'text/csv;charset=utf-8');
  closeBoardExportMenu(true);
  showToast(t('📊 CSV 파일 다운로드 (' + tasks.length + '건)', '📊 Downloaded CSV (' + tasks.length + ' tasks)'), 'success');
 });
}
if ($('boardExportDlJson')) {
 $('boardExportDlJson').addEventListener('click', () => {
  const tasks = lastFilteredBoardTasks.slice();
  const jsonStr = formatTasksAsJson(tasks, { resolveName: displayName });
  downloadBoardExportFile(currentBoardExportFilename('json'), jsonStr, 'application/json;charset=utf-8');
  closeBoardExportMenu(true);
  showToast(t('🧾 JSON 파일 다운로드 (' + tasks.length + '건)', '🧾 Downloaded JSON (' + tasks.length + ' tasks)'), 'success');
 });
}

// W4: Message Reply-Thread Inspector Drawer
let activeThreadRootId = null;
let threadDrawerReturnFocus = null;

function renderThreadDrawer() {
 const drawer = $('ktmThreadDrawer');
 if (!drawer || drawer.hidden || activeThreadRootId == null) return;
 const idx = lastRenderedRoomThreadIndex || buildReplyThreadsIndex(lastRenderedRoomTimeline);
 const rootItem = idx.getRootItem(activeThreadRootId);
 const replies = idx.getReplies(activeThreadRootId);
 const cntEl = $('ktmThreadCount');
 if (cntEl) cntEl.textContent = String(replies.length);
 const rootBox = $('ktmThreadRoot');
 if (rootBox) {
  rootBox.replaceChildren();
  if (rootItem) {
   const who = rootItem.fromMe ? t('나', 'Me') : displayName(rootItem.fromId, rootItem.fromAlias);
   const meta = el('div', 'ktm-thread-meta');
   meta.append(el('strong', '', who), el('time', '', localHourMinute(rootItem.sent_at) || relative(rootItem.sent_at)));
   const body = el('div', 'ktm-thread-text');
   body.append(renderMentionParagraph(rootItem.text, body));
   rootBox.append(meta, body);
  } else {
   rootBox.append(el('p', 'empty', t('원본 메시지를 찾을 수 없습니다.', 'Original message not found.')));
  }
 }
 const listBox = $('ktmThreadList');
 if (listBox) {
  listBox.replaceChildren();
  if (!replies.length) {
   listBox.append(el('p', 'empty', t('아직 답장이 없습니다. 아래에서 첫 답장을 남겨보세요.', 'No replies yet. Send the first reply below.')));
  } else {
   for (const rep of replies) {
    const itemEl = el('article', 'ktm-thread-item');
    const who = rep.fromMe ? t('나', 'Me') : displayName(rep.fromId, rep.fromAlias);
    const meta = el('div', 'ktm-thread-meta');
    meta.append(el('strong', '', who), el('time', '', localHourMinute(rep.sent_at) || relative(rep.sent_at)));
    const body = el('div', 'ktm-thread-text');
    body.append(renderMentionParagraph(rep.text, body));
    itemEl.append(meta, body);
    listBox.append(itemEl);
   }
  }
 }
 const form = $('ktmThreadForm');
 const isHistory = lastRenderedRoomCfg && lastRenderedRoomCfg.type === 'history';
 if (form) form.hidden = Boolean(isHistory);
}
function renderThreadDrawerIfOpen() {
 const drawer = $('ktmThreadDrawer');
 if (drawer && !drawer.hidden && activeThreadRootId != null) renderThreadDrawer();
}
function openThreadDrawer(rootId, triggerEl = null) {
 const drawer = $('ktmThreadDrawer');
 if (!drawer || rootId == null) return;
 if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(false);
 activeThreadRootId = Number(rootId);
 threadDrawerReturnFocus = triggerEl || document.activeElement;
 status('ktmThreadStatus', '');
 drawer.hidden = false;
 renderThreadDrawer();
 requestAnimationFrame(() => {
  drawer.classList.add('open');
  const inp = $('ktmThreadInput');
  const form = $('ktmThreadForm');
  if (inp && form && !form.hidden) inp.focus();
  else if ($('ktmThreadClose')) $('ktmThreadClose').focus();
 });
}
function closeThreadDrawer(restoreFocus = true) {
 const drawer = $('ktmThreadDrawer');
 const prevRootId = activeThreadRootId;
 const prevFocus = threadDrawerReturnFocus;
 activeThreadRootId = null;
 threadDrawerReturnFocus = null;
 if (!drawer) return;
 drawer.classList.remove('open');
 drawer.hidden = true;
 status('ktmThreadStatus', '');
 if (restoreFocus) {
  requestAnimationFrame(() => {
   if (prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
    try { prevFocus.focus(); return; } catch {}
   }
   if (prevRootId != null && $('ktmLog')) {
    const fallbackPill = $('ktmLog').querySelector('.kt-thread-pill[data-thread-root-id="' + String(prevRootId) + '"]');
    if (fallbackPill) { try { fallbackPill.focus(); } catch {} }
   }
  });
 }
}
if ($('ktmThreadClose')) $('ktmThreadClose').addEventListener('click', () => closeThreadDrawer(true));
if ($('ktmThreadInput')) {
 $('ktmThreadInput').addEventListener('keydown', event => {
  if (event.key === 'Escape') {
   event.preventDefault();
   event.stopPropagation();
   closeThreadDrawer(true);
   return;
  }
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
   event.preventDefault();
   if ($('ktmThreadForm')) $('ktmThreadForm').requestSubmit();
  }
 });
}
if ($('ktmThreadForm')) {
 $('ktmThreadForm').addEventListener('submit', async event => {
  event.preventDefault();
  if (activeThreadRootId == null) return;
  const input = $('ktmThreadInput');
  const sendBtn = $('ktmThreadSend');
  const bodyText = input ? input.value.trim() : '';
  if (!bodyText) return;
  const cfg = roomConfig(activeRoomId);
  const idx = lastRenderedRoomThreadIndex || buildReplyThreadsIndex(lastRenderedRoomTimeline);
  const rootItem = idx.getRootItem(activeThreadRootId);
  const resolved = resolveEffectiveTargets(bodyText, cfg, rootItem || null);
  const sendTargets = resolved.targets;
  if (!sendTargets.length) {
   status('ktmThreadStatus', t('전송할 대상 봇이 없습니다.', 'No target bots available.'));
   return;
  }
  status('ktmThreadStatus', '');
  if (sendBtn) sendBtn.disabled = true;
  try {
   const me = mePeer();
   const payload = {
    text: bodyText,
    room_id: cfg.id,
    reply_to_id: activeThreadRootId,
   };
   if (me) payload.from_id = me.id;
   if (sendTargets.length === 1) payload.to_id = sendTargets[0];
   else payload.to_ids = sendTargets;
   await api('/api/messages', { method: 'POST', body: JSON.stringify(payload) });
   if (input) input.value = '';
   const fromId = me ? me.id : 'dashboard';
   for (const tid of sendTargets) pulse({ from_id: fromId, to_id: tid });
   await refresh();
   renderMessenger(false);
   renderThreadDrawer();
   if (input) input.focus();
  } catch (error) {
   status('ktmThreadStatus', (error && error.message) ? error.message : t('답장 전송 실패', 'Failed to send reply'));
  } finally {
   if (sendBtn) sendBtn.disabled = false;
  }
 });
}

// --- R4 UX Controllers (Issues #35-#39) ---
// #35: PMS Board Swimlane Grouping
const BOARD_GROUP_BY_STORAGE_KEY = 'peers_bridge.boardGroupBy';
let boardGroupBy = 'status';
try { boardGroupBy = normalizeBoardGroupBy(localStorage.getItem(BOARD_GROUP_BY_STORAGE_KEY)); } catch {}
const collapsedSwimlanes = new Set();

function syncBoardGroupByUi() {
 const groupEl = $('boardGroupBy');
 const barEl = $('boardGroupBar');
 const labelEl = $('boardGroupLabel');
 const groupingHidden = boardViewMode !== 'board';
 if (barEl) barEl.hidden = false;
 if (labelEl) labelEl.hidden = groupingHidden;
 if (groupEl) groupEl.hidden = groupingHidden;
 if (!groupEl) return;
 for (const btn of groupEl.querySelectorAll('button[data-group-by]')) {
  btn.setAttribute('aria-pressed', String(btn.dataset.groupBy === boardGroupBy));
 }
}
function setBoardGroupBy(nextMode) {
 boardGroupBy = normalizeBoardGroupBy(nextMode);
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board'); try { localStorage.setItem(BOARD_GROUP_BY_STORAGE_KEY, boardGroupBy); } catch {}
 syncBoardGroupByUi();
 renderBoard();
}
function wireSwimlaneDropZone(colEl) {
 if (!colEl) return;
 colEl.addEventListener('dragover', ev => {
  ev.preventDefault();
  if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'move';
  colEl.classList.add('drop-active');
 });
 colEl.addEventListener('dragleave', ev => {
  if (!ev.relatedTarget || !colEl.contains(ev.relatedTarget)) colEl.classList.remove('drop-active');
 });
 colEl.addEventListener('drop', async ev => {
  ev.preventDefault();
  colEl.classList.remove('drop-active');
  const rawId = (ev.dataTransfer && ev.dataTransfer.getData('text/plain')) || draggedTaskId;
  const tid = Number(rawId);
  const nextStatus = colEl.dataset.status;
  const lanePrio = colEl.dataset.lanePriority || '';
  lastDragEndAt = Date.now();
  if (!Number.isInteger(tid) || tid <= 0 || !nextStatus) return;
  const tk = boardTasks().find(x => Number(x.id) === tid);
  if (!tk) return;
  const needPrioPatch = Boolean(lanePrio && normalizeTaskPriorityCanonical(tk.priority) !== lanePrio);
  if (needPrioPatch) {
   const prevStatus = tk.status;
   const prevPrio = tk.priority;
   tk.status = nextStatus;
   tk.priority = lanePrio;
   renderBoard();
   if (inspectorTaskId === tid) renderTaskInspectorIfOpen();
   try {
    await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify({ status: nextStatus, priority: lanePrio }) });
    showToast(t('업무 #' + tid + ' 이동됨', 'Task #' + tid + ' moved'), 'success');
    await refresh();
   } catch (error) {
    tk.status = prevStatus;
    tk.priority = prevPrio;
    renderBoard();
    if (inspectorTaskId === tid) renderTaskInspectorIfOpen();
    showToast((error && error.message) ? error.message : t('업무 이동 실패', 'Failed to move task'), 'warn');
   }
   return;
  }
  void moveTaskStatus(tid, nextStatus);
 });
}
function renderBoardSwimlanes(visible, allTasksLength, createBoardCard) {
 const wrap = $('boardSwimlanes');
 if (!wrap) return;
 wrap.replaceChildren();
 const lanes = groupBoardTasksBySwimlane(visible, boardGroupBy, peers());
 if (!lanes.length) {
  const hasActiveFilter = Boolean(boardAssigneeFilter || boardSearchQuery.trim() || boardHighOnly || boardUnassignedOnly || boardHideDone || boardStatusFilter);
  const emptyBox = el('div', 'empty-state');
  emptyBox.append(el('p', 'empty', hasActiveFilter && allTasksLength ? t('필터 조건에 맞는 업무가 없습니다.', 'No tasks match active filters.') : t('등록된 업무가 없습니다.', 'No tasks yet.')));
  if (hasActiveFilter && allTasksLength) {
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
  wrap.append(emptyBox);
  return;
 }
 for (const lane of lanes) {
  const isCollapsed = collapsedSwimlanes.has(lane.key);
  const laneCls = 'board-swimlane'
   + (lane.kind === 'priority' && lane.priority ? (' lane-prio-' + lane.priority) : '')
   + (isCollapsed ? ' is-collapsed' : '');
  const sec = el('section', laneCls);
  sec.dataset.swimlaneKey = lane.key;
  const head = el('header', 'board-swimlane-head');
  const laneTitle = t(lane.titleKo, lane.titleEn);
  const toggleBtn = el('button', 'board-swimlane-toggle');
  toggleBtn.type = 'button';
  toggleBtn.setAttribute('aria-expanded', String(!isCollapsed));
  toggleBtn.setAttribute('aria-label', t(laneTitle + ' 스윔레인 접기 또는 펼치기', 'Toggle ' + laneTitle + ' swimlane'));
  const chev = el('span', 'board-swimlane-chev', '▾');
  chev.setAttribute('aria-hidden', 'true');
  toggleBtn.append(chev, el('span', '', laneTitle));
  toggleBtn.addEventListener('click', () => {
   if (collapsedSwimlanes.has(lane.key)) collapsedSwimlanes.delete(lane.key);
   else collapsedSwimlanes.add(lane.key);
   renderBoard();
  });
  const cntBadge = el('span', 'board-swimlane-cnt', t(lane.count + '건', String(lane.count)));
  head.append(toggleBtn, cntBadge);
  sec.append(head);

  const colsGrid = el('div', 'board-swimlane-cols' + (boardHideDone ? ' hide-done' : ''));
  colsGrid.hidden = isCollapsed;
  for (const st of BOARD_STATUSES) {
   const col = el('section', 'board-col');
   col.dataset.status = st.id;
   if (lane.kind === 'priority' && lane.priority) col.dataset.lanePriority = lane.priority;
   wireSwimlaneDropZone(col);
   const colHead = el('header', 'board-col-head');
   const stTasks = (lane.byStatus && lane.byStatus[st.id]) ? lane.byStatus[st.id] : [];
   const colTitle = el('span', 'board-col-title');
   colTitle.append(createKubaiIcon(st.kubIcon || 'board', { size: 'sm' }), el('span', 'kub-lbl', t(st.ko, st.en)));
   colHead.append(
    colTitle,
    el('span', 'board-col-cnt', String(stTasks.length))
   );
   const colBody = el('div', 'board-col-body');
   if (!stTasks.length) {
    colBody.append(el('p', 'empty', '—'));
   } else {
    for (const tk of stTasks) colBody.append(createBoardCard(tk));
   }
   col.append(colHead, colBody);
   colsGrid.append(col);
  }
  sec.append(colsGrid);
  wrap.append(sec);
 }
}
if ($('boardGroupBy')) {
 $('boardGroupBy').addEventListener('click', ev => {
  const btn = ev.target.closest('button[data-group-by]');
  if (!btn) return;
  setBoardGroupBy(btn.dataset.groupBy || 'status');
 });
}

// #36: Interactive Markdown Checklist Subtasks in #taskInspectorDrawer (serialized optimistic PATCH)
const checklistPatchChains = new Map();
const checklistPendingCount = new Map();
const checklistCommittedDesc = new Map();

function enqueueTaskDescriptionPatch(taskId, transformFn) {
 const tid = Number(taskId);
 const tk = boardTasks().find(x => Number(x.id) === tid);
 if (!tk || typeof transformFn !== 'function') return;
 const prevPending = checklistPendingCount.get(tid) || 0;
 if (prevPending === 0) checklistCommittedDesc.set(tid, text(tk.description));
 const currentDesc = text(tk.description);
 const nextDesc = transformFn(currentDesc);
 if (nextDesc === currentDesc) return;

 // Optimistic UI update immediately
 tk.description = nextDesc;
 if ($('taskInspectorDesc') && Number($('taskInspectorId')?.value) === tid && document.activeElement !== $('taskInspectorDesc')) {
  $('taskInspectorDesc').value = nextDesc;
 }
 renderTaskInspectorChecklist(tk);
 renderBoard();

 checklistPendingCount.set(tid, prevPending + 1);
 const prevChain = checklistPatchChains.get(tid) || Promise.resolve();
 const nextChain = prevChain.then(async () => {
  try {
   await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify({ description: nextDesc }) });
   checklistCommittedDesc.set(tid, nextDesc);
  } catch (error) {
   const rollbackDesc = checklistCommittedDesc.has(tid) ? checklistCommittedDesc.get(tid) : currentDesc;
   const liveTk = boardTasks().find(x => Number(x.id) === tid);
   if (liveTk) {
    liveTk.description = rollbackDesc;
    if ($('taskInspectorDesc') && Number($('taskInspectorId')?.value) === tid) $('taskInspectorDesc').value = rollbackDesc;
    if (inspectorTaskId === tid) renderTaskInspectorChecklist(liveTk);
   }
   renderBoard();
   showToast((error && error.message) ? error.message : t('체크리스트 저장 실패: 변경을 되돌렸습니다', 'Failed to save checklist: reverted'), 'warn');
  } finally {
   const rem = Math.max(0, (checklistPendingCount.get(tid) || 1) - 1);
   checklistPendingCount.set(tid, rem);
   if (rem === 0) {
    checklistPatchChains.delete(tid);
    checklistPendingCount.delete(tid);
    try { await refresh(); } catch {}
   }
  }
 });
 checklistPatchChains.set(tid, nextChain);
}

function renderTaskInspectorChecklist(tk) {
 const badge = $('taskInspectorChecklistBadge');
 const track = $('taskInspectorChecklistTrack');
 const fill = $('taskInspectorChecklistFill');
 const list = $('taskInspectorChecklistList');
 if (!tk || !list) return;
 const parsed = parseMarkdownChecklist(tk.description);
 const isDoneAll = parsed.total > 0 && parsed.done === parsed.total;
 if (badge) {
  badge.hidden = parsed.total === 0;
  badge.textContent = parsed.done + '/' + parsed.total;
  badge.classList.toggle('is-complete', isDoneAll);
 }
 if (track) track.hidden = parsed.total === 0;
 if (fill) {
  fill.style.transform = 'scaleX(' + (parsed.total > 0 ? Math.max(0, Math.min(1, parsed.ratio)) : 0) + ')';
  fill.classList.toggle('is-complete', isDoneAll);
 }
 list.replaceChildren();
 if (!parsed.items.length) {
  list.append(el('p', 'form-note', t('체크리스트 항목이 없습니다. 아래에서 하위 할 일을 추가하거나 설명에 - [ ] 형식으로 작성하세요.', 'No checklist subtasks yet. Add one below or write - [ ] items in the description.')));
  return;
 }
 for (const item of parsed.items) {
  const row = el('label', 'task-cl-item' + (item.checked ? ' is-done' : ''));
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.checked = item.checked;
  cb.setAttribute('aria-label', t('하위 할 일: ' + (item.text || ('#' + (item.index + 1))), 'Subtask: ' + (item.text || ('#' + (item.index + 1)))));
  cb.addEventListener('change', () => {
   enqueueTaskDescriptionPatch(tk.id, cur => toggleMarkdownChecklistItem(cur, item.index));
  });
  row.append(cb, el('span', 'task-cl-text', item.text || t('(내용 없음)', '(untitled)')));
  list.append(row);
 }
}
if ($('taskInspectorSubtaskForm')) {
 $('taskInspectorSubtaskForm').addEventListener('submit', ev => {
  ev.preventDefault();
  const inp = $('taskInspectorSubtaskInput');
  const tid = Number($('taskInspectorId')?.value || inspectorTaskId);
  if (!inp || !Number.isInteger(tid) || tid <= 0) return;
  const val = inp.value.trim();
  if (!val) { inp.focus(); return; }
  inp.value = '';
  enqueueTaskDescriptionPatch(tid, cur => appendMarkdownChecklistItem(cur, val));
  inp.focus();
 });
}

// #37: Desktop Dual Split-Pane (>= 1200px) inside #messengerDialog
const MESSENGER_SPLIT_MODE_KEY = 'peers_bridge.messengerSplitMode';
const MESSENGER_SPLIT_ROOM_KEY = 'peers_bridge.messengerSplitRoom';
let messengerSplitMode = 'off';
try { messengerSplitMode = normalizeMessengerSplitMode(localStorage.getItem(MESSENGER_SPLIT_MODE_KEY)); } catch {}
let messengerSplitRoomId = '';
try { messengerSplitRoomId = text(localStorage.getItem(MESSENGER_SPLIT_ROOM_KEY)).trim(); } catch {}
let messengerSplitBoardFilter = 'all';

function isDesktopSplitEligible() {
 return typeof window !== 'undefined' && window.innerWidth >= 1200;
}
function syncSplitPaneLayout() {
 const dlg = $('messengerDialog');
 const pane = $('ktmSplitPane');
 const btn = $('ktmSplitBtn');
 const boardView = $('ktmSplitBoardView');
 const roomView = $('ktmSplitRoomView');
 const isActive = messengerSplitMode !== 'off' && isDesktopSplitEligible();
 if (dlg) dlg.classList.toggle('split-open', isActive);
 if (pane) pane.hidden = !isActive;
 // Track 3: split pane and bot inspector panel are mutually exclusive surfaces.
 if (isActive && typeof closeKtmBotPanel === 'function' && $('ktmBotPanel') && !$('ktmBotPanel').hidden) closeKtmBotPanel(false);
 if (btn) {
  btn.setAttribute('aria-pressed', String(isActive));
  const modeTxt = messengerSplitMode === 'board'
   ? t('분할 화면: 업무 보드 (클릭하여 방 비교로 전환)', 'Split view: Board (click for Room compare)')
   : (messengerSplitMode === 'room'
    ? t('분할 화면: 보조 대화방 (클릭하여 끄기)', 'Split view: Secondary room (click to close)')
    : t('분할 화면 켜기 (업무 보드 / 보조 대화방)', 'Enable split view (Board / Secondary room)'));
  btn.setAttribute('aria-label', modeTxt);
  btn.title = modeTxt;
 }
 if ($('ktmSplitModeBoardBtn')) $('ktmSplitModeBoardBtn').setAttribute('aria-pressed', String(messengerSplitMode === 'board'));
 if ($('ktmSplitModeRoomBtn')) $('ktmSplitModeRoomBtn').setAttribute('aria-pressed', String(messengerSplitMode === 'room'));
 if (boardView) boardView.hidden = messengerSplitMode !== 'board';
 if (roomView) roomView.hidden = messengerSplitMode !== 'room';
}
function setMessengerSplitMode(nextMode, persist = true) {
 messengerSplitMode = normalizeMessengerSplitMode(nextMode);
 if (persist) {
  try { localStorage.setItem(MESSENGER_SPLIT_MODE_KEY, messengerSplitMode); } catch {}
 }
 syncSplitPaneLayout();
 renderSplitPaneIfOpen();
}
function renderSplitBoardView() {
 const list = $('ktmSplitBoardList');
 if (!list) return;
 list.replaceChildren();
 const all = boardTasks();
 const filtered = messengerSplitBoardFilter === 'all'
  ? all
  : all.filter(tk => normalizeTaskStatusCanonical(tk.status) === messengerSplitBoardFilter);
 if (!filtered.length) {
  list.append(el('p', 'empty', t('표시할 업무가 없습니다.', 'No tasks to show.')));
  return;
 }
 const statusIcon = { queued: '⏳', in_progress: '⚡', review: '👀', done: '✅' };
 for (const tk of filtered.slice(0, 40)) {
  const st = normalizeTaskStatusCanonical(tk.status);
  const btn = el('button', 'ktm-split-task');
  btn.type = 'button';
  btn.setAttribute('aria-label', t('업무 #' + tk.id + ' ' + text(tk.title) + ' 열기', 'Open task #' + tk.id + ' ' + text(tk.title)));
  const top = el('span', 'ktm-split-task-top');
  const left = el('span', '', (statusIcon[st] || '⏳') + ' #' + tk.id + (normalizeTaskPriorityCanonical(tk.priority) === 'high' ? ' 🔥' : ''));
  const cl = parseMarkdownChecklist(tk.description);
  const rightTxt = cl.total > 0 ? ('☑ ' + cl.done + '/' + cl.total) : relative(tk.updated_at || tk.created_at);
  top.append(left, el('span', '', rightTxt));
  btn.append(top, el('span', 'ktm-split-task-title', text(tk.title)));
  btn.addEventListener('click', () => {
   closeMessengerIfOpenForNav();
   focusBoardTask(tk.id);
   requestAnimationFrame(() => openTaskInspector(tk.id));
  });
  list.append(btn);
 }
}
function renderSplitRoomView() {
 const sel = $('ktmSplitRoomSelect');
 const msgBox = $('ktmSplitRoomMessages');
 if (!sel || !msgBox) return;
 const rooms = typeof collectSearchableRooms === 'function' ? collectSearchableRooms() : [{ id: 'direct:hubbot', name: t('허브봇', 'HubBot') }];
 if (!messengerSplitRoomId || !rooms.some(r => r.id === messengerSplitRoomId)) {
  const alt = rooms.find(r => r.id !== activeRoomId) || rooms[0];
  messengerSplitRoomId = alt ? alt.id : 'direct:hubbot';
 }
 sel.replaceChildren();
 for (const r of rooms) {
  const opt = document.createElement('option');
  opt.value = r.id;
  opt.textContent = r.name;
  if (r.id === messengerSplitRoomId) opt.selected = true;
  sel.append(opt);
 }
 msgBox.replaceChildren();
 const cfg = roomConfig(messengerSplitRoomId);
 const roomIdx = buildRoomIndex(messengerMessagePool());
 const raw = roomMessages(cfg, roomIdx);
 const timeline = groupRoomTimeline(raw, cfg, roomIdx.map);
 const recent = timeline.slice(-20);
 if (!recent.length) {
  msgBox.append(el('p', 'empty', t('이 대화방에 최근 메시지가 없습니다.', 'No recent messages in this room.')));
  return;
 }
 for (const item of recent) {
  const card = el('article', 'ktm-split-msg');
  const who = item.fromMe ? t('나', 'Me') : displayName(item.fromId, item.fromAlias);
  const head = el('div', 'ktm-split-msg-head');
  head.append(el('strong', '', who), el('time', '', localHourMinute(item.sent_at) || relative(item.sent_at)));
  const bodyTxt = text(item.text).trim()
   || (Array.isArray(item.attachments) && item.attachments.length ? ('📎 ' + item.attachments.map(a => text(a.name || 'file')).join(', ')) : t('(내용 없음)', '(empty)'));
  card.append(head, el('div', 'ktm-split-msg-body', clipText(bodyTxt, 240)));
  msgBox.append(card);
 }
 msgBox.scrollTop = msgBox.scrollHeight;
}
function renderSplitPaneIfOpen() {
 const dlg = $('messengerDialog');
 if (!dlg || !dlg.open) return;
 syncSplitPaneLayout();
 if (messengerSplitMode === 'off' || !isDesktopSplitEligible()) return;
 if (messengerSplitMode === 'board') renderSplitBoardView();
 else if (messengerSplitMode === 'room') renderSplitRoomView();
}
if ($('ktmSplitBtn')) {
 $('ktmSplitBtn').addEventListener('click', () => {
  setMessengerSplitMode(nextMessengerSplitMode(messengerSplitMode), true);
 });
}
if ($('ktmSplitModeBoardBtn')) $('ktmSplitModeBoardBtn').addEventListener('click', () => setMessengerSplitMode('board', true));
if ($('ktmSplitModeRoomBtn')) $('ktmSplitModeRoomBtn').addEventListener('click', () => setMessengerSplitMode('room', true));
if ($('ktmSplitCloseBtn')) $('ktmSplitCloseBtn').addEventListener('click', () => setMessengerSplitMode('off', true));
if ($('ktmSplitBoardFilter')) {
 $('ktmSplitBoardFilter').addEventListener('change', () => {
  messengerSplitBoardFilter = $('ktmSplitBoardFilter').value || 'all';
  renderSplitBoardView();
 });
}
if ($('ktmSplitOpenBoardBtn')) {
 $('ktmSplitOpenBoardBtn').addEventListener('click', () => {
  closeMessengerIfOpenForNav();
  setBoardMode(true);
 });
}
if ($('ktmSplitQuickAddForm')) {
 $('ktmSplitQuickAddForm').addEventListener('submit', async ev => {
  ev.preventDefault();
  const inp = $('ktmSplitQuickAddInput');
  const submitBtn = $('ktmSplitQuickAddSubmit');
  if (!inp) return;
  const title = inp.value.trim();
  if (!title) { inp.focus(); return; }
  if (submitBtn) submitBtn.disabled = true;
  try {
   const me = mePeer();
   await api('/api/tasks', {
    method: 'POST',
    body: JSON.stringify({
     title,
     status: 'queued',
     priority: 'normal',
     dispatch: false,
     ...(me ? { from_id: me.id } : {}),
    }),
   });
   inp.value = '';
   await refresh();
   renderSplitBoardView();
   showToast(t('업무가 추가되었습니다: ' + clipText(title, 44), 'Task added: ' + clipText(title, 44)), 'success');
  } catch (error) {
   showToast((error && error.message) ? error.message : t('업무 추가 실패', 'Failed to add task'), 'warn');
  } finally {
   if (submitBtn) submitBtn.disabled = false;
   inp.focus();
  }
 });
}
if ($('ktmSplitRoomSelect')) {
 $('ktmSplitRoomSelect').addEventListener('change', () => {
  messengerSplitRoomId = $('ktmSplitRoomSelect').value || 'direct:hubbot';
  try { localStorage.setItem(MESSENGER_SPLIT_ROOM_KEY, messengerSplitRoomId); } catch {}
  renderSplitRoomView();
 });
}
if ($('ktmSplitSwitchRoomBtn')) {
 $('ktmSplitSwitchRoomBtn').addEventListener('click', () => {
  if (messengerSplitRoomId) selectMessengerRoom(messengerSplitRoomId);
 });
}
window.addEventListener('resize', () => {
 if ($('messengerDialog') && $('messengerDialog').open) renderSplitPaneIfOpen();
 renderBoardAnalyticsStrip(boardTasks());
});

// #38: In-Room Media, Files & Links Gallery Drawer inside #messengerDialog
let galleryActiveTab = 'all';
let galleryReturnFocus = null;

function renderGalleryDrawer() {
 const drawer = $('ktmGalleryDrawer');
 const list = $('ktmGalleryList');
 if (!drawer || drawer.hidden || !list) return;
 const extracted = extractRoomGalleryItems(lastRenderedRoomTimeline, {
  buildAttachmentUrl: (att, inline) => (att && att.id) ? attachmentUrl(att.id, Boolean(inline)) : '',
  resolveSender: msg => msg.fromMe ? t('나', 'Me') : displayName(msg.fromId, msg.fromAlias),
 });
 if ($('ktmGalleryCount')) $('ktmGalleryCount').textContent = String(extracted.counts.all);
 const tabsEl = $('ktmGalleryTabs');
 if (tabsEl) {
  for (const key of ['all', 'files', 'links']) {
   const cntNode = tabsEl.querySelector('[data-gallery-count="' + key + '"]');
   if (cntNode) cntNode.textContent = String(extracted.counts[key] || 0);
  }
  for (const btn of tabsEl.querySelectorAll('button[data-gallery-tab]')) {
   btn.setAttribute('aria-pressed', String(btn.dataset.galleryTab === galleryActiveTab));
  }
 }
 const items = galleryActiveTab === 'all'
  ? extracted.items
  : extracted.items.filter(it => it.category === galleryActiveTab);
 list.replaceChildren();
 if (!items.length) {
  list.append(el('p', 'empty', galleryActiveTab === 'files'
   ? t('이 대화방에 공유된 파일·미디어가 없습니다.', 'No files or media shared in this room yet.')
   : (galleryActiveTab === 'links'
    ? t('이 대화방에 공유된 링크가 없습니다.', 'No links shared in this room yet.')
    : t('이 대화방에 공유된 미디어·파일·링크가 없습니다.', 'No media, files, or links in this room yet.'))));
  return;
 }
 for (const it of items) {
  const card = el('article', 'ktm-gallery-card');
  const thumb = el('button', 'ktm-gallery-thumb');
  thumb.type = 'button';
  if (it.mediaKind === 'image') {
   thumb.setAttribute('aria-label', t(it.label + ' 이미지 확대 보기', 'Preview image ' + it.label));
   const img = document.createElement('img');
   img.loading = 'lazy';
   img.alt = it.label;
   img.src = it.inlineUrl;
   thumb.append(img);
   thumb.addEventListener('click', () => openImageLightbox(it.inlineUrl, it.label, it.url));
  } else {
   const ico = it.mediaKind === 'video' ? '🎬' : (it.mediaKind === 'audio' ? '🎵' : (it.mediaKind === 'link' ? '🔗' : '📄'));
   thumb.textContent = ico;
   thumb.setAttribute('aria-label', t(it.label + ' 열기', 'Open ' + it.label));
   thumb.addEventListener('click', () => {
    if (it.category === 'links' && typeof openLinkSafetyDialog === 'function') openLinkSafetyDialog(it.url, it.label);
    else if (isSafeGalleryUrl(it.url)) window.open(it.url, '_blank', 'noopener,noreferrer');
   });
  }

  const info = el('div', 'ktm-gallery-info');
  const a = document.createElement('a');
  a.className = 'ktm-gallery-link';
  a.href = isSafeGalleryUrl(it.url) ? it.url : '#';
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  a.textContent = it.category === 'links' ? (it.host ? (it.host + ' · ' + clipText(it.label, 48)) : clipText(it.label, 54)) : it.label;
  a.title = it.url;
  if (it.category === 'links' && typeof openLinkSafetyDialog === 'function') {
   a.addEventListener('click', ev => {
    ev.preventDefault();
    openLinkSafetyDialog(it.url, it.label);
   });
  }
  const metaParts = [];
  if (it.senderName) metaParts.push(it.senderName);
  if (it.sentAt) metaParts.push(localHourMinute(it.sentAt) || relative(it.sentAt));
  if (it.size > 0) metaParts.push(fileSize(it.size));
  const meta = el('div', 'ktm-gallery-meta', metaParts.join(' · '));
  const acts = el('div', 'ktm-gallery-acts');
  if (it.msgId) {
   const jumpBtn = el('button', 'ktm-gallery-jump', t('💬 메시지로 이동', '💬 Jump to message'));
   jumpBtn.type = 'button';
   jumpBtn.dataset.galleryJump = it.msgId;
   jumpBtn.setAttribute('aria-label', t('원본 메시지로 이동', 'Jump to source message'));
   jumpBtn.addEventListener('click', () => {
    if (window.innerWidth < 960) closeGalleryDrawer(false);
    jumpToMessageBubble(it.msgId);
   });
   acts.append(jumpBtn);
  }
  info.append(a, meta, acts);
  card.append(thumb, info);
  list.append(card);
 }
}
function renderGalleryDrawerIfOpen() {
 const drawer = $('ktmGalleryDrawer');
 if (drawer && !drawer.hidden) renderGalleryDrawer();
}
function openGalleryDrawer(triggerEl = null) {
 const drawer = $('ktmGalleryDrawer');
 if (!drawer) return;
 if (typeof closeThreadDrawer === 'function') closeThreadDrawer(false);
 if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(false);
 if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(false);
 galleryReturnFocus = triggerEl || document.activeElement;
 drawer.hidden = false;
 if ($('ktmGalleryBtn')) $('ktmGalleryBtn').setAttribute('aria-expanded', 'true');
 renderGalleryDrawer();
 requestAnimationFrame(() => {
  drawer.classList.add('open');
  if ($('ktmGalleryClose')) $('ktmGalleryClose').focus();
 });
}
function closeGalleryDrawer(restoreFocus = true) {
 const drawer = $('ktmGalleryDrawer');
 const prevFocus = galleryReturnFocus;
 galleryReturnFocus = null;
 if ($('ktmGalleryBtn')) $('ktmGalleryBtn').setAttribute('aria-expanded', 'false');
 if (!drawer) return;
 drawer.classList.remove('open');
 drawer.hidden = true;
 if (restoreFocus && prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
  requestAnimationFrame(() => { try { prevFocus.focus(); } catch {} });
 }
}
if ($('ktmGalleryBtn')) {
 $('ktmGalleryBtn').addEventListener('click', () => {
  const drawer = $('ktmGalleryDrawer');
  if (drawer && !drawer.hidden) closeGalleryDrawer(true);
  else openGalleryDrawer($('ktmGalleryBtn'));
 });
}
if ($('ktmGalleryClose')) $('ktmGalleryClose').addEventListener('click', () => closeGalleryDrawer(true));
if ($('ktmGalleryTabs')) {
 $('ktmGalleryTabs').addEventListener('click', ev => {
  const btn = ev.target.closest('button[data-gallery-tab]');
  if (!btn) return;
  galleryActiveTab = btn.dataset.galleryTab || 'all';
  renderGalleryDrawer();
 });
}

// #39: Code & Mermaid Fullscreen Artifact Inspector Dialog (sibling .showModal())
let codeArtifactState = { kind: 'code', lang: 'code', source: '', svgDataUrl: '', mode: 'code', filename: 'artifact.txt' };
let codeArtifactReturnFocus = null;
let codeArtifactSuppressFocusRestore = false;

function renderCodeArtifactViewMode() {
 const diagramPane = $('codeArtifactDiagramPane');
 const codePane = $('codeArtifactCodePane');
 const tabs = $('codeArtifactMermaidTabs');
 const diagBtn = $('codeArtifactViewDiagramBtn');
 const srcBtn = $('codeArtifactViewSourceBtn');
 const isDiagramKind = codeArtifactState.kind === 'mermaid' || codeArtifactState.kind === 'svg';
 if (tabs) tabs.hidden = !isDiagramKind;
 const showDiagram = isDiagramKind && codeArtifactState.mode === 'diagram';
 if (diagramPane) diagramPane.hidden = !showDiagram;
 if (codePane) codePane.hidden = showDiagram;
 if (diagBtn) diagBtn.setAttribute('aria-pressed', String(showDiagram));
 if (srcBtn) srcBtn.setAttribute('aria-pressed', String(!showDiagram));
}
function renderCodeArtifactDiagramPreview() {
 const pane = $('codeArtifactDiagramPane');
 if (!pane) return;
 pane.replaceChildren();
 const mountSvgImg = dataUrl => {
  pane.replaceChildren();
  const img = document.createElement('img');
  img.alt = codeArtifactState.lang + ' diagram';
  img.src = dataUrl;
  pane.append(img);
 };
 if (codeArtifactState.svgDataUrl) {
  mountSvgImg(codeArtifactState.svgDataUrl);
  return;
 }
 if (codeArtifactState.kind === 'svg') {
  const dataUrl = sanitizeSvgToDataUrl(codeArtifactState.source);
  if (dataUrl) {
   codeArtifactState.svgDataUrl = dataUrl;
   mountSvgImg(dataUrl);
  } else {
   codeArtifactState.mode = 'code';
   renderCodeArtifactViewMode();
  }
  return;
 }
 if (codeArtifactState.kind === 'mermaid') {
  const cacheKey = (theme === 'light' ? 'light' : 'dark') + ':' + codeArtifactState.source;
  const cached = mermaidRenderCache.get(cacheKey);
  if (cached && cached.dataUrl) {
   codeArtifactState.svgDataUrl = cached.dataUrl;
   mountSvgImg(cached.dataUrl);
   return;
  }
  pane.append(el('p', 'form-note', t('Mermaid 다이어그램 렌더링 중…', 'Rendering Mermaid diagram…')));
  ensureMermaidLib().then(async m => {
   m.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    theme: theme === 'light' ? 'default' : 'dark',
    htmlLabels: false,
    flowchart: { htmlLabels: false, useMaxWidth: true },
    fontFamily: '-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif',
   });
   const uid = 'pb_mmd_art_' + (++mermaidUidSeq) + '_' + Date.now().toString(36);
   const res = await m.render(uid, codeArtifactState.source);
   const cleanUrl = sanitizeSvgToDataUrl(res && res.svg ? res.svg : '');
   if (!cleanUrl) throw new Error('Invalid rendered SVG');
   mermaidRenderCache.set(cacheKey, { dataUrl: cleanUrl });
   codeArtifactState.svgDataUrl = cleanUrl;
   if ($('codeArtifactDialog') && $('codeArtifactDialog').open) mountSvgImg(cleanUrl);
  }).catch(() => {
   if ($('codeArtifactDialog') && $('codeArtifactDialog').open) {
    pane.replaceChildren(el('p', 'form-note', t('Mermaid 렌더 실패 — 소스 보기에서 코드를 확인하세요.', 'Mermaid render failed — switch to Source view.')));
   }
  });
 }
}
function openCodeArtifactDialog(opts = {}) {
 const dlg = $('codeArtifactDialog');
 if (!dlg) return;
 const source = String(opts.source == null ? '' : opts.source);
 const meta = buildCodeArtifactMeta(source, opts.lang || 'code', opts.kind || 'code');
 const isDiagramKind = meta.kind === 'mermaid' || meta.kind === 'svg';
 codeArtifactState = {
  kind: meta.kind,
  lang: meta.lang,
  source: source.replace(/\r\n?/g, '\n'),
  svgDataUrl: isSafeGalleryUrl(opts.svgDataUrl || '') || String(opts.svgDataUrl || '').startsWith('data:image/svg+xml;') ? String(opts.svgDataUrl || '') : '',
  mode: isDiagramKind ? 'diagram' : 'code',
  filename: meta.filename,
 };
 codeArtifactReturnFocus = opts.triggerEl || document.activeElement;
 codeArtifactSuppressFocusRestore = false;

 if ($('codeArtifactLangBadge')) $('codeArtifactLangBadge').textContent = meta.lang.toUpperCase();
 if ($('codeArtifactLinesBadge')) {
  $('codeArtifactLinesBadge').textContent = t(meta.lineCount + '줄', meta.lineCount + (meta.lineCount === 1 ? ' line' : ' lines'));
 }
 const lineNums = $('codeArtifactLineNums');
 if (lineNums) {
  lineNums.replaceChildren();
  const totalLines = Math.max(1, meta.lineCount);
  for (let i = 1; i <= totalLines; i++) {
   const li = document.createElement('li');
   li.textContent = String(i);
   lineNums.append(li);
  }
 }
 if ($('codeArtifactCode')) $('codeArtifactCode').textContent = codeArtifactState.source;
 renderCodeArtifactViewMode();
 if (isDiagramKind) renderCodeArtifactDiagramPreview();
 if (!dlg.open) dlg.showModal();
 if ($('codeArtifactCloseBtn')) $('codeArtifactCloseBtn').focus();
}
function closeCodeArtifactDialog(restoreFocus = true) {
 const dlg = $('codeArtifactDialog');
 if (!dlg || !dlg.open) return;
 if (!restoreFocus) codeArtifactSuppressFocusRestore = true;
 dlg.close();
}
if ($('codeArtifactViewDiagramBtn')) {
 $('codeArtifactViewDiagramBtn').addEventListener('click', () => {
  codeArtifactState.mode = 'diagram';
  renderCodeArtifactViewMode();
  renderCodeArtifactDiagramPreview();
 });
}
if ($('codeArtifactViewSourceBtn')) {
 $('codeArtifactViewSourceBtn').addEventListener('click', () => {
  codeArtifactState.mode = 'code';
  renderCodeArtifactViewMode();
 });
}
if ($('codeArtifactCopyBtn')) {
 $('codeArtifactCopyBtn').addEventListener('click', () => {
  copyPlainText(codeArtifactState.source, $('codeArtifactCopyBtn'));
 });
}
if ($('codeArtifactDownloadBtn')) {
 $('codeArtifactDownloadBtn').addEventListener('click', () => {
  downloadBoardExportFile(codeArtifactState.filename, codeArtifactState.source, 'text/plain;charset=utf-8');
  showToast(t('⬇ ' + codeArtifactState.filename + ' 다운로드 시작', '⬇ Downloading ' + codeArtifactState.filename), 'success');
 });
}
if ($('codeArtifactCloseBtn')) $('codeArtifactCloseBtn').addEventListener('click', () => closeCodeArtifactDialog(true));
if ($('codeArtifactDialog')) {
 $('codeArtifactDialog').addEventListener('click', ev => {
  if (ev.target === $('codeArtifactDialog')) closeCodeArtifactDialog(true);
 });
 $('codeArtifactDialog').addEventListener('cancel', ev => {
  ev.preventDefault();
  closeCodeArtifactDialog(true);
 });
 $('codeArtifactDialog').addEventListener('close', () => {
  const prev = codeArtifactReturnFocus;
  const suppress = codeArtifactSuppressFocusRestore;
  codeArtifactReturnFocus = null;
  codeArtifactSuppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}

function syncR4StaticLang() {
 const setNodeTxt = (id, ko, en) => { setKubBtnLabel(id, t(ko, en)); };
 const setNodeAria = (id, ko, en) => { const n = $(id); if (n) n.setAttribute('aria-label', t(ko, en)); };
 const setNodePh = (id, ko, en) => { const n = $(id); if (n) n.placeholder = t(ko, en); };

 setNodeAria('boardGroupBar', '업무 그룹 기준', 'Task grouping controls');
 setNodeTxt('boardGroupLabel', '그룹 기준', 'Group by');
 setNodeAria('boardGroupBy', '업무 그룹 기준 선택', 'Select task grouping mode');
 setNodeTxt('boardGroupStatusBtn', '상태', 'Status');
 setNodeAria('boardGroupStatusBtn', '상태별 보기', 'Group by status');
 setNodeTxt('boardGroupPriorityBtn', '우선순위', 'Priority');
 setNodeAria('boardGroupPriorityBtn', '우선순위별 스윔레인', 'Group by priority swimlanes');
 setNodeTxt('boardGroupAssigneeBtn', '담당 봇', 'Assignee');
 setNodeAria('boardGroupAssigneeBtn', '담당 봇별 스윔레인', 'Group by assignee swimlanes');
 setNodeAria('boardDensityBtn', '보드 밀도 전환', 'Toggle board density');
 if (typeof syncBoardDensityUi === 'function') syncBoardDensityUi();
 setNodeAria('boardSwimlanes', '스윔레인 보드', 'Swimlane board');

 setNodeAria('taskInspectorChecklistSection', '하위 체크리스트', 'Checklist subtasks');
 setNodeTxt('taskInspectorChecklistLbl', '체크리스트', 'Checklist');
 setNodePh('taskInspectorSubtaskInput', '+ 하위 할 일 추가…', '+ Add subtask…');
 setNodeAria('taskInspectorSubtaskInput', '하위 할 일 추가', 'Add subtask');
 setNodeTxt('taskInspectorSubtaskAdd', '+ 추가', '+ Add');
 setNodeAria('taskInspectorSubtaskAdd', '하위 할 일 추가', 'Add subtask');

 setNodeAria('ktmGalleryBtn', '미디어·파일·링크 갤러리', 'Open Media, Files & Links gallery');
 if ($('ktmGalleryBtn')) $('ktmGalleryBtn').title = t('미디어 · 파일 · 링크', 'Media, Files & Links');
 setNodeAria('ktmGalleryDrawer', '대화방 미디어·파일·링크', 'Room media, files & links gallery');
 setNodeTxt('ktmGalleryTitle', '미디어 · 파일 · 링크', 'Media, Files & Links');
 setNodeAria('ktmGalleryClose', '갤러리 닫기', 'Close gallery drawer');
 setNodeAria('ktmGalleryTabs', '갤러리 항목 필터', 'Filter gallery items');
 const setGalleryTabLbl = (id, ko, en, ariaKo, ariaEn) => {
  const btn = $(id);
  if (!btn) return;
  const lbl = btn.querySelector('.ktm-gallery-tab-lbl');
  if (lbl) lbl.textContent = t(ko, en);
  btn.setAttribute('aria-label', t(ariaKo, ariaEn));
 };
 setGalleryTabLbl('ktmGalleryTabAll', '전체', 'All', '전체 항목 보기', 'Show all gallery items');
 setGalleryTabLbl('ktmGalleryTabFiles', '파일·미디어', 'Files & Media', '파일 및 미디어 보기', 'Show files and media');
 setGalleryTabLbl('ktmGalleryTabLinks', '링크', 'Links', '링크 보기', 'Show links');

 setNodeAria('ktmSplitPane', '분할 보조 패널', 'Split side pane');
 setNodeTxt('ktmSplitModeBoardBtn', '보드', 'Board');
 setNodeAria('ktmSplitModeBoardBtn', '업무 보드 분할 보기', 'Split view: Task Board');
 setNodeTxt('ktmSplitModeRoomBtn', '방 비교', 'Room');
 setNodeAria('ktmSplitModeRoomBtn', '보조 대화방 분할 보기', 'Split view: Secondary Room');
 setNodeAria('ktmSplitCloseBtn', '분할 패널 닫기', 'Close split pane');
 setNodeTxt('ktmSplitOpenBoardBtn', '전체 보드', 'Full Board');
 setNodeAria('ktmSplitOpenBoardBtn', '전체 업무 현황판 열기', 'Open full Task Board');
 setNodeAria('ktmSplitBoardFilter', '분할 보드 상태 필터', 'Filter split board by status');
 const splitBoardOpts = $('ktmSplitBoardFilter') ? $('ktmSplitBoardFilter').options : [];
 for (const opt of splitBoardOpts) {
  if (opt.value === 'all') opt.textContent = t('전체 상태', 'All statuses');
  else if (opt.value === 'queued') opt.textContent = t('대기', 'Queued');
  else if (opt.value === 'in_progress') opt.textContent = t('진행 중', 'In Progress');
  else if (opt.value === 'review') opt.textContent = t('확인 필요', 'Review');
  else if (opt.value === 'done') opt.textContent = t('완료', 'Done');
 }
 setNodePh('ktmSplitQuickAddInput', '+ 빠른 업무 추가…', '+ Quick-add task…');
 setNodeAria('ktmSplitQuickAddInput', '분할 패널에서 빠른 업무 추가', 'Quick-add task in split pane');
 setNodeTxt('ktmSplitQuickAddSubmit', '+ 추가', '+ Add');
 setNodeAria('ktmSplitQuickAddSubmit', '빠른 업무 추가', 'Add task');
 setNodeAria('ktmSplitRoomSelect', '보조 대화방 선택', 'Select secondary room');
 setNodeTxt('ktmSplitSwitchRoomBtn', '이 방으로', 'Switch to this room');
 setNodeAria('ktmSplitSwitchRoomBtn', '선택한 보조 대화방으로 전환', 'Switch to selected secondary room');

 if (typeof syncBotPanelTraceStaticLang === 'function') syncBotPanelTraceStaticLang();

 setNodeTxt('codeArtifactViewDiagramBtn', '다이어그램', 'Diagram');
 setNodeAria('codeArtifactViewDiagramBtn', '렌더링된 다이어그램 보기', 'View rendered diagram');
 setNodeTxt('codeArtifactViewSourceBtn', '소스', 'Source');
 setNodeAria('codeArtifactViewSourceBtn', '원본 소스 코드 보기', 'View source code');
 setNodeTxt('codeArtifactCopyBtn', '복사', 'Copy');
 setNodeAria('codeArtifactCopyBtn', '아티팩트 코드 복사', 'Copy artifact code');
 setNodeTxt('codeArtifactDownloadBtn', '다운로드', 'Download');
 setNodeAria('codeArtifactDownloadBtn', '아티팩트 파일 다운로드', 'Download artifact file');
 setNodeAria('codeArtifactCloseBtn', '코드 아티팩트 창 닫기', 'Close code artifact inspector');

 syncBoardGroupByUi();
 syncSplitPaneLayout();
 renderGalleryDrawerIfOpen();
 renderSplitPaneIfOpen();
}

// --- R5 UX Runtime: Timeline View (#45), Activity Feed (#46), Task Templates (#47), Room Goal (#48) & Smart Catch-Up (#49) ---
let lastMessengerRoomEntries = [];
let activityFeedFilter = 'all';
let activityFeedReturnFocus = null;
let activityFeedSuppressFocusRestore = false;
const taskTemplatesStore = createTaskTemplatesStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.taskTemplates');
const roomGoalsStore = createRoomGoalsStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.roomGoals');

// #45: Timeline / Agenda Board View
function renderBoardTimeline(visibleTasks, peerById, allTasksLength) {
 const wrap = $('boardTimelineWrap');
 if (!wrap) return;
 wrap.replaceChildren();
 const list = Array.isArray(visibleTasks) ? visibleTasks : [];
 if (!list.length) {
  const hasActiveFilter = Boolean(boardAssigneeFilter || boardSearchQuery.trim() || boardHighOnly || boardUnassignedOnly || boardHideDone || boardStatusFilter);
  const emptyBox = el('div', 'empty-state');
  emptyBox.append(el('p', 'empty', hasActiveFilter && allTasksLength ? t('필터 조건에 맞는 업무가 없습니다.', 'No tasks match active filters.') : t('등록된 업무가 없습니다.', 'No tasks yet.')));
  const cta = el('button', 'empty-state-cta primary', hasActiveFilter && allTasksLength ? t('필터 초기화', 'Reset filters') : t('+ 새 업무 추가', '+ New task'));
  cta.type = 'button';
  cta.addEventListener('click', () => {
   if (hasActiveFilter && allTasksLength) resetBoardFilters();
   else openTaskDialog(null);
  });
  emptyBox.append(cta);
  wrap.append(emptyBox);
  return;
 }
 const nowMs = Date.now();
 const buckets = groupTasksByTimeline(list, nowMs);
 for (const bucket of buckets) {
  if (!bucket.tasks.length) continue;
  const sec = el('section', 'btl-bucket');
  sec.dataset.bucket = bucket.key;
  const head = el('header', 'btl-bucket-head');
  head.append(el('span', 'btl-bucket-title', t(bucket.labelKo, bucket.label)), el('span', 'btl-bucket-cnt', String(bucket.tasks.length)));
  sec.append(head);
  const rows = el('div', 'btl-list');
  for (const tk of bucket.tasks) {
   const row = el('div', 'btl-row');
   row.dataset.taskId = String(tk.id);
   row.tabIndex = 0;
   const stInfo = BOARD_STATUSES.find(s => s.id === tk.status) || BOARD_STATUSES[0];
   const nextSt = nextCycleTaskStatus(tk.status);
   const nextInfo = BOARD_STATUSES.find(s => s.id === nextSt) || BOARD_STATUSES[0];
   const stBtn = el('button', 'btl-status-btn st-' + text(stInfo.id), stInfo.icon + ' ' + t(stInfo.ko, stInfo.en));
   stBtn.type = 'button';
   stBtn.setAttribute('aria-label', t('상태 변경 → ' + nextInfo.ko, 'Cycle status → ' + nextInfo.en));
   stBtn.title = stBtn.getAttribute('aria-label');
   stBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    void moveTaskStatus(tk.id, nextSt);
   });
   const main = el('div', 'btl-main');
   if (tk.priority === 'high') main.append(el('span', 'btl-prio-high', t('긴급', 'HIGH')));
   main.append(el('span', 'btl-title', '#' + tk.id + ' ' + text(tk.title)));
   const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
   for (const aid of assignees.slice(0, 2)) {
    const p = peerById.get(aid);
    main.append(el('span', 'btl-assignee', p ? peerLabel(p) : displayName(aid)));
   }
   const ageEl = el('span', 'btl-age', formatRelativeAgeBadge(tk.updated_at || tk.created_at, nowMs));
   ageEl.title = text(tk.updated_at || tk.created_at);
   row.append(stBtn, main, ageEl);
   if (typeof decorateBoardTaskTopic === 'function') decorateBoardTaskTopic(row, tk);
   row.addEventListener('click', ev => {
    if (ev.target.closest('button')) return;
    openTaskInspector(tk.id, row);
   });
   row.addEventListener('keydown', ev => {
    if ((ev.key === 'Enter' || ev.key === ' ') && ev.target === row) {
     ev.preventDefault();
     openTaskInspector(tk.id, row);
    }
   });
   rows.append(row);
  }
  sec.append(rows);
  wrap.append(sec);
 }
}

// #46: Unified Workspace Activity & Audit Feed Dialog
function getDashboardDeviceId(storage = null) {
 const store = storage || (typeof localStorage !== 'undefined' ? localStorage : null);
 const storageKey = 'peers_bridge.deviceId';
 if (!store || typeof store.getItem !== 'function' || typeof store.setItem !== 'function') return 'web-ephemeral';
 try {
  const existing = String(store.getItem(storageKey) || '').trim();
  if (/^[A-Za-z0-9._:-]{1,128}$/.test(existing)) return existing;
  let suffix = '';
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
   suffix = crypto.randomUUID().replace(/-/g, '').slice(0, 20);
  } else {
   suffix = Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
  }
  const deviceId = ('web-' + suffix).slice(0, 128);
  store.setItem(storageKey, deviceId);
  return deviceId;
 } catch {
  return 'web-ephemeral';
 }
}
const dashboardDeviceId = getDashboardDeviceId();
const activityFeedCatchupState = {
 events: [],
 cursorSeq: 0,
 nextSinceSeq: 0,
 latestSeq: 0,
 hasMore: false,
 upToDate: false,
 offline: false,
 loading: false,
 loaded: false,
 unreadCount: 0,
 inFlight: null,
};
function activityFeedAckEligibility() {
 const state = activityFeedCatchupState;
 if (activityFeedFilter !== 'all') return { ok: false, reason: 'filtered' };
 if (state.offline) return { ok: false, reason: 'offline' };
 if (state.loading || !state.loaded) return { ok: false, reason: 'partial' };
 const nextSeq = Number(state.nextSinceSeq) || 0;
 const latestSeq = Number(state.latestSeq) || 0;
 if (state.hasMore || nextSeq < latestSeq || !state.upToDate) return { ok: false, reason: 'partial' };
 return { ok: true, reason: '' };
}
function syncActivityFeedAckButton() {
 const btn = $('activityFeedAckBtn');
 if (!btn) return;
 const verdict = activityFeedAckEligibility();
 btn.disabled = !verdict.ok;
 btn.textContent = t('모두 읽음', 'Mark all read');
 let title = t('서버 활동 커서를 현재 위치까지 명시적으로 읽음 처리합니다.', 'Explicitly mark the server activity cursor as read up to the current position.');
 if (verdict.reason === 'filtered') title = t('필터가 적용된 보기에서는 읽음 처리할 수 없습니다. 전체 보기로 전환하세요.', 'Filtered views cannot be marked read. Switch to the unfiltered view.');
 else if (verdict.reason === 'offline') title = t('서버 활동 피드에 연결되지 않아 읽음 처리할 수 없습니다.', 'Cannot mark read while the server activity feed is unavailable.');
 else if (verdict.reason === 'partial') title = t('아직 전체 활동을 따라잡지 못해 읽음 처리할 수 없습니다.', 'Cannot mark read until the full activity backlog is caught up.');
 btn.title = title;
 btn.setAttribute('aria-label', title);
}
async function refreshActivityFeedCatchup() {
 const state = activityFeedCatchupState;
 if (state.inFlight) return state.inFlight;
 state.loading = true;
 state.offline = false;
 syncActivityFeedAckButton();
 const deviceId = getDashboardDeviceId();
 const flight = (async () => {
  try {
   const cursorResp = await api('/api/devices/' + encodeURIComponent(deviceId) + '/cursor');
   let since = Math.max(0, Number(cursorResp && cursorResp.last_seq) || 0);
   const cursorLatest = Math.max(0, Number(cursorResp && cursorResp.latest_seq) || 0);
   const events = [];
   const seenSeqs = new Set();
   let latestSeq = cursorLatest;
   let nextSinceSeq = since;
   let hasMore = false;
   for (let pageNo = 0; pageNo < 5; pageNo += 1) {
    const pageResp = await api('/api/activity?since_seq=' + encodeURIComponent(String(since)) + '&limit=200');
    const pageEvents = Array.isArray(pageResp && pageResp.events) ? pageResp.events : [];
    for (const ev of pageEvents) {
     const seq = Number(ev && ev.seq);
     if (!Number.isInteger(seq) || seq <= 0 || seenSeqs.has(seq)) continue;
     seenSeqs.add(seq);
     events.push(ev);
    }
    latestSeq = Math.max(0, Number(pageResp && pageResp.latest_seq) || latestSeq);
    nextSinceSeq = Math.max(0, Number(pageResp && pageResp.next_since_seq) || since);
    hasMore = Boolean(pageResp && pageResp.has_more);
    if (!hasMore || !pageEvents.length) break;
    if (nextSinceSeq <= since) break;
    since = nextSinceSeq;
   }
   state.events = events;
   state.cursorSeq = Math.max(0, Number(cursorResp && cursorResp.last_seq) || 0);
   state.nextSinceSeq = nextSinceSeq;
   state.latestSeq = latestSeq;
   state.hasMore = hasMore;
   state.upToDate = !hasMore && nextSinceSeq >= latestSeq;
   state.offline = false;
   state.loaded = true;
   state.unreadCount = Math.max(0, Number(cursorResp && cursorResp.unread_count) || 0);
  } catch {
   state.events = [];
   state.offline = true;
   state.upToDate = false;
   state.loaded = false;
   state.unreadCount = 0;
  } finally {
   state.loading = false;
   state.inFlight = null;
   syncActivityFeedAckButton();
   updateActivityFeedBadge();
   renderActivityFeedIfOpen();
  }
 })();
 state.inFlight = flight;
 return flight;
}
async function acknowledgeActivityFeedCursor() {
 const verdict = activityFeedAckEligibility();
 if (!verdict.ok) {
  syncActivityFeedAckButton();
  return false;
 }
 const btn = $('activityFeedAckBtn');
 if (btn) btn.disabled = true;
 try {
  const state = activityFeedCatchupState;
  const requestedSeq = Math.max(0, Math.min(Number(state.nextSinceSeq) || 0, Number(state.latestSeq) || 0));
  const resp = await api('/api/devices/' + encodeURIComponent(getDashboardDeviceId()) + '/cursor', {
   method: 'POST',
   body: JSON.stringify({ last_seq: requestedSeq }),
  });
  const ackedSeq = Math.max(0, Number(resp && resp.last_seq) || requestedSeq);
  const latestSeq = Math.max(0, Number(resp && resp.latest_seq) || state.latestSeq);
  state.cursorSeq = ackedSeq;
  state.latestSeq = latestSeq;
  state.upToDate = ackedSeq >= latestSeq && !state.hasMore;
  state.nextSinceSeq = Math.max(state.nextSinceSeq, ackedSeq);
  state.unreadCount = Math.max(0, Number(resp && resp.unread_count) || 0);
  if (typeof showToast === 'function') showToast(t('활동 피드를 모두 읽음 처리했습니다.', 'Activity feed marked as read.'), 'success');
  updateActivityFeedBadge();
  renderActivityFeedIfOpen();
  return true;
 } catch (err) {
  if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
  return false;
 } finally {
  syncActivityFeedAckButton();
 }
}
function updateActivityFeedBadge() {
 const badge = $('activityFeedBadge');
 if (!badge) return;
 const pendingCnt = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending').length;
 const serverUnread = activityFeedCatchupState.loaded && !activityFeedCatchupState.offline ? Math.max(0, Number(activityFeedCatchupState.unreadCount) || 0) : 0;
 const badgeCount = Math.max(pendingCnt, serverUnread);
 badge.hidden = badgeCount <= 0;
 badge.textContent = badgeCount > 99 ? '99+' : String(badgeCount);
 if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
}
function renderActivityFeed() {
 const listEl = $('activityFeedList'), cntEl = $('activityFeedCount');
 if (!listEl) return;
 const allMsgs = typeof collectSearchableMessages === 'function'
  ? collectSearchableMessages(displayed ? displayed.recent_messages : [], roomHistoryCache)
  : (displayed && Array.isArray(displayed.recent_messages) ? displayed.recent_messages : []);
 const rawItems = buildWorkspaceActivityFeed({
  messages: allMsgs,
  approvals: displayed && Array.isArray(displayed.approvals) ? displayed.approvals : [],
  tasks: boardTasks(),
  peers: peers(),
  activity_events: activityFeedCatchupState.events,
 }, {
  limit: 80,
  resolveName: displayName,
  resolveRoom: m => (typeof resolveSearchMessageRoomId === 'function' ? resolveSearchMessageRoomId(m) : (text(m && m.room_id) || 'all')),
 });
 const visible = filterWorkspaceActivityFeed(rawItems, activityFeedFilter);
 syncActivityFeedAckButton();
 if (cntEl) cntEl.textContent = String(visible.length);
 if ($('activityFeedTabs')) {
  for (const tabBtn of $('activityFeedTabs').querySelectorAll('[data-af-filter]')) {
   tabBtn.setAttribute('aria-selected', String(tabBtn.dataset.afFilter === activityFeedFilter));
  }
 }
 listEl.replaceChildren();
 if (activityFeedCatchupState.offline) {
  listEl.append(el('p', 'empty af-cursor-note', t('서버 활동 커서를 불러오지 못했습니다. 읽음 처리는 비활성화됩니다.', 'Could not load the server activity cursor. Mark-read is disabled.')));
 } else if (activityFeedCatchupState.loaded && !activityFeedCatchupState.upToDate) {
  listEl.append(el('p', 'empty af-cursor-note', t('서버 활동 백로그를 모두 가져오지 못했습니다. 읽음 처리는 비활성화됩니다.', 'The server activity backlog is only partially loaded. Mark-read is disabled.')));
 }
 if (!visible.length) {
  listEl.append(el('p', 'empty', t('표시할 최근 활동이 없습니다.', 'No recent activity for this filter.')));
  return;
 }
 const nowMs = Date.now();
 const kindKubIcon = { messages: 'chat', tasks: 'board', approvals: 'bell', peers: 'bot' };
 for (const it of visible) {
  const btn = el('button', 'af-item');
  btn.type = 'button';
  btn.dataset.afKind = it.kind;
  const main = el('div', 'af-item-main');
  const top = el('div', 'af-item-top');
  const titleSpan = el('span', 'af-item-title');
  titleSpan.append(createKubaiIcon(kindKubIcon[it.kind] || 'bolt', { size: 'sm' }), el('span', 'kub-lbl', it.title));
  top.append(titleSpan);
  if (it.badge) top.append(el('span', 'af-item-badge' + (it.urgent ? ' is-urgent' : ''), it.badge));
  main.append(top);
  if (it.detail) main.append(el('span', 'af-item-detail', it.detail));
  const age = el('span', 'af-item-age', formatRelativeAgeBadge(it.ts || it.iso, nowMs));
  btn.append(main, age);
  btn.addEventListener('click', () => jumpFromActivityFeed(it));
  listEl.append(btn);
 }
}
function renderActivityFeedIfOpen() {
 const dlg = $('activityFeedDialog');
 if (dlg && dlg.open) renderActivityFeed();
}
function openActivityFeedDialog(triggerEl = null) {
 const dlg = $('activityFeedDialog');
 if (!dlg) return;
 const rawAnchor = triggerEl || document.activeElement;
 activityFeedReturnFocus = typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor(rawAnchor) : rawAnchor;
 activityFeedSuppressFocusRestore = false;
 renderActivityFeed();
 void refreshActivityFeedCatchup();
 if (!dlg.open) dlg.showModal();
 const closeBtn = $('activityFeedCloseBtn');
 if (closeBtn) closeBtn.focus();
}
function closeActivityFeedDialog(restoreFocus = true) {
 const dlg = $('activityFeedDialog');
 activityFeedSuppressFocusRestore = !restoreFocus;
 if (dlg && dlg.open) dlg.close();
}
function jumpFromActivityFeed(item) {
 if (!item || !item.target) return;
 closeActivityFeedDialog(false);
 if (typeof navigateToWorkspaceTarget === 'function') {
  navigateToWorkspaceTarget(item.target);
  return;
 }
 const target = item.target;
 if (target.type === 'object_thread') {
  void openObjectThread(target.objectKind, target.objectId);
  if (target.msgId != null && typeof jumpToMessageBubble === 'function') {
   setTimeout(() => jumpToMessageBubble(target.msgId), 360);
  }
 } else if (target.type === 'room') {
  openMessengerRoom(target.roomId || 'direct:hubbot', { explicitJump: target.msgId != null });
  if (target.msgId != null && typeof jumpToMessageBubble === 'function') {
   requestAnimationFrame(() => jumpToMessageBubble(target.msgId));
   setTimeout(() => jumpToMessageBubble(target.msgId), 260);
  }
 } else if (target.type === 'task') {
  closeMessengerIfOpenForNav();
  if (typeof focusBoardTask === 'function') focusBoardTask(target.taskId);
  else setBoardMode(true);
  requestAnimationFrame(() => openTaskInspector(target.taskId));
 } else if (target.type === 'peer') {
  closeMessengerIfOpenForNav();
  setBoardMode(false);
  if (target.peerId && typeof selectPeer === 'function') selectPeer(target.peerId);
 }
}
if ($('activityFeedBtn')) {
 $('activityFeedBtn').addEventListener('click', () => openActivityFeedDialog(typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor($('activityFeedBtn')) : $('activityFeedBtn')));
}
if ($('activityFeedCloseBtn')) {
 $('activityFeedCloseBtn').addEventListener('click', () => closeActivityFeedDialog(true));
}
if ($('activityFeedAckBtn')) {
 $('activityFeedAckBtn').addEventListener('click', event => {
  event.preventDefault();
  event.stopPropagation();
  void acknowledgeActivityFeedCursor();
 });
}
if ($('activityFeedTabs')) {
 for (const tabBtn of $('activityFeedTabs').querySelectorAll('[data-af-filter]')) {
  tabBtn.addEventListener('click', () => {
   activityFeedFilter = tabBtn.dataset.afFilter || 'all';
   renderActivityFeed();
  });
 }
}
if ($('activityFeedDialog')) {
 $('activityFeedDialog').addEventListener('click', ev => {
  if (ev.target === $('activityFeedDialog')) closeActivityFeedDialog(true);
 });
 $('activityFeedDialog').addEventListener('cancel', ev => {
  ev.preventDefault();
  closeActivityFeedDialog(true);
 });
 $('activityFeedDialog').addEventListener('close', () => {
  const prev = activityFeedReturnFocus;
  const suppress = activityFeedSuppressFocusRestore;
  activityFeedReturnFocus = null;
  activityFeedSuppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}

// #47: Reusable Task Templates inside #taskDialog
function renderTaskTemplateSelect(selectedId = '') {
 const sel = $('taskTemplateSelect'), delBtn = $('taskTemplateDelBtn');
 if (!sel) return;
 sel.replaceChildren();
 const placeholder = el('option', '', t('템플릿 선택…', 'Choose template…'));
 placeholder.value = '';
 sel.append(placeholder);
 for (const tpl of taskTemplatesStore.list()) {
  const opt = el('option', '', (tpl.builtin ? '★ ' : '• ') + (lang === 'ko' && tpl.nameKo ? tpl.nameKo : tpl.name));
  opt.value = tpl.id;
  sel.append(opt);
 }
 sel.value = selectedId || '';
 if (delBtn) delBtn.hidden = !sel.value || sel.value.startsWith('builtin:');
}
function syncTaskTemplateDialogUi(existing) {
 const bar = $('taskTemplateBar'), saveRow = $('taskTemplateSaveRow'), nameInp = $('taskTemplateNameInput');
 if (bar) bar.hidden = Boolean(existing);
 if (saveRow) saveRow.hidden = true;
 if (nameInp) nameInp.value = '';
 renderTaskTemplateSelect('');
}
if ($('taskTemplateSelect')) {
 $('taskTemplateSelect').addEventListener('change', () => {
  const sel = $('taskTemplateSelect'), delBtn = $('taskTemplateDelBtn');
  const tpl = taskTemplatesStore.get(sel.value);
  if (delBtn) delBtn.hidden = !tpl || tpl.builtin;
  if (!tpl) return;
  const applied = applyTaskTemplateToFields(tpl, $('taskTitleInput') ? $('taskTitleInput').value : '');
  if (!applied) return;
  if ($('taskTitleInput')) $('taskTitleInput').value = applied.title;
  if ($('taskPrioritySelect')) $('taskPrioritySelect').value = applied.priority;
  if ($('taskDescInput')) $('taskDescInput').value = applied.description;
 });
}
if ($('taskTemplateSaveBtn')) {
 $('taskTemplateSaveBtn').addEventListener('click', () => {
  const saveRow = $('taskTemplateSaveRow'), nameInp = $('taskTemplateNameInput');
  if (!saveRow) return;
  saveRow.hidden = !saveRow.hidden;
  if (!saveRow.hidden && nameInp) { nameInp.value = ''; nameInp.focus(); }
 });
}
if ($('taskTemplateCancelSaveBtn')) {
 $('taskTemplateCancelSaveBtn').addEventListener('click', () => {
  if ($('taskTemplateSaveRow')) $('taskTemplateSaveRow').hidden = true;
 });
}
if ($('taskTemplateConfirmSaveBtn')) {
 $('taskTemplateConfirmSaveBtn').addEventListener('click', () => {
  const nameInp = $('taskTemplateNameInput');
  const rawName = nameInp ? nameInp.value.trim() : '';
  if (!rawName) { if (nameInp) nameInp.focus(); return; }
  const titleVal = $('taskTitleInput') ? $('taskTitleInput').value.trim() : '';
  const prefixMatch = titleVal.match(/^(\[[^\]]+\]\s*)/);
  const saved = taskTemplatesStore.save({
   name: rawName,
   titlePrefix: prefixMatch ? prefixMatch[1] : (titleVal ? titleVal.slice(0, 24) + ' ' : ''),
   priority: $('taskPrioritySelect') ? $('taskPrioritySelect').value : 'normal',
   description: $('taskDescInput') ? $('taskDescInput').value : '',
  });
  if (saved) {
   renderTaskTemplateSelect(saved.id);
   if ($('taskTemplateSaveRow')) $('taskTemplateSaveRow').hidden = true;
   showToast(t('템플릿 저장됨: ' + saved.name, 'Template saved: ' + saved.name), 'success');
  }
 });
}
if ($('taskTemplateDelBtn')) {
 $('taskTemplateDelBtn').addEventListener('click', () => {
  const sel = $('taskTemplateSelect');
  if (!sel || !sel.value) return;
  if (taskTemplatesStore.remove(sel.value)) {
   renderTaskTemplateSelect('');
   showToast(t('사용자 템플릿 삭제됨', 'Custom template deleted'), 'success');
  }
 });
}

// #48: Per-Room Goal / Pinned Announcement Bar
// Goal bar is hidden by default (CEO feedback); toggled via #ktmGoalToolbarBtn in the header acts.
let ktmGoalBarVisible = false;
function closeKtmGoalEditor(restoreFocus = false) {
 const form = $('ktmGoalEditForm'), view = $('ktmGoalView');
 if (form) form.hidden = true;
 if (view) view.hidden = false;
 if (restoreFocus && $('ktmGoalEditBtn')) $('ktmGoalEditBtn').focus();
}
function renderKtmGoalBar(roomId = activeRoomId) {
 const bar = $('ktmGoalBar'), txtEl = $('ktmGoalText'), toggleBtn = $('ktmGoalToggleBtn');
 const editBtn = $('ktmGoalEditBtn'), clearBtn = $('ktmGoalClearBtn');
 if (!bar || !txtEl) return;
 const rid = String(roomId || '');
 const entry = roomGoalsStore.get(rid);
 const goalToolbarBtn = $('ktmGoalToolbarBtn');
 if (!rid || rid === 'history') { bar.hidden = true; if (goalToolbarBtn) goalToolbarBtn.setAttribute('aria-expanded', 'false'); return; }
 bar.hidden = !ktmGoalBarVisible;
 if (goalToolbarBtn) {
  goalToolbarBtn.setAttribute('aria-expanded', String(ktmGoalBarVisible));
  goalToolbarBtn.setAttribute('data-has-goal', entry && entry.text ? 'true' : 'false');
 }
 const collapsed = Boolean(entry && entry.collapsed);
 bar.classList.toggle('is-collapsed', collapsed);
 if (toggleBtn) toggleBtn.setAttribute('aria-expanded', String(!collapsed));
 if (entry && entry.text) {
  txtEl.textContent = collapsed ? (entry.text.slice(0, 42) + (entry.text.length > 42 ? '…' : '')) : entry.text;
  txtEl.title = entry.text;
  txtEl.classList.remove('is-empty');
  if (editBtn) { setKubSlotIcon(editBtn, 'edit', 'sm'); setKubBtnLabel(editBtn, t('편집', 'Edit')); }
  if (clearBtn) clearBtn.hidden = false;
 } else {
  txtEl.textContent = t('대화방 목표 없음', 'No room goal pinned');
  txtEl.title = '';
  txtEl.classList.add('is-empty');
  if (editBtn) { setKubSlotIcon(editBtn, 'plus', 'sm'); setKubBtnLabel(editBtn, t('목표 설정', 'Set goal')); }
  if (clearBtn) clearBtn.hidden = true;
 }
}
if ($('ktmGoalToolbarBtn')) {
 $('ktmGoalToolbarBtn').addEventListener('click', () => {
  ktmGoalBarVisible = !ktmGoalBarVisible;
  renderKtmGoalBar(activeRoomId);
  if (ktmGoalBarVisible) {
   const entry = roomGoalsStore.get(activeRoomId);
   if ((!entry || !entry.text) && $('ktmGoalEditBtn')) $('ktmGoalEditBtn').focus();
  }
 });
}
if ($('ktmGoalToggleBtn')) {
 $('ktmGoalToggleBtn').addEventListener('click', () => {
  const entry = roomGoalsStore.get(activeRoomId);
  if (!entry) return;
  roomGoalsStore.setCollapsed(activeRoomId, !entry.collapsed);
  renderKtmGoalBar(activeRoomId);
 });
}
if ($('ktmGoalEditBtn')) {
 $('ktmGoalEditBtn').addEventListener('click', () => {
  const form = $('ktmGoalEditForm'), view = $('ktmGoalView'), inp = $('ktmGoalInput');
  if (!form || !view || !inp) return;
  const entry = roomGoalsStore.get(activeRoomId);
  inp.value = entry ? entry.text : '';
  view.hidden = true;
  form.hidden = false;
  inp.focus();
  inp.select();
 });
}
if ($('ktmGoalClearBtn')) {
 $('ktmGoalClearBtn').addEventListener('click', () => {
  roomGoalsStore.clear(activeRoomId);
  closeKtmGoalEditor(false);
  renderKtmGoalBar(activeRoomId);
  showToast(t('대화방 목표가 지워졌습니다', 'Room goal cleared'), 'success');
 });
}
if ($('ktmGoalCancelBtn')) {
 $('ktmGoalCancelBtn').addEventListener('click', () => closeKtmGoalEditor(true));
}
if ($('ktmGoalInput')) {
 $('ktmGoalInput').addEventListener('keydown', ev => {
  if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); closeKtmGoalEditor(true); }
 });
}
if ($('ktmGoalEditForm')) {
 $('ktmGoalEditForm').addEventListener('submit', ev => {
  ev.preventDefault();
  const inp = $('ktmGoalInput');
  roomGoalsStore.set(activeRoomId, inp ? inp.value : '');
  closeKtmGoalEditor(false);
  renderKtmGoalBar(activeRoomId);
 });
}

// #49: Smart Next Unread / Needs You Catch-Up Pill
function updateKtmNextUnreadPill() {
 const btn = $('ktmNextUnreadBtn'), lbl = $('ktmNextUnreadLabel'), cnt = $('ktmNextUnreadCount');
 if (!btn) return;
 const picked = pickNextNeedsYouRoom(lastMessengerRoomEntries, activeRoomId);
 if (!picked.room) {
  btn.hidden = true;
  return;
 }
 btn.hidden = false;
 if (lbl) lbl.textContent = t('다음 확인: ' + clipText(picked.room.name, 14), 'Next: ' + clipText(picked.room.name, 14));
 if (cnt) cnt.textContent = String(picked.remaining);
 btn.setAttribute('aria-label', t('다음 확인 필요 대화방으로 이동: ' + picked.room.name + ' (Alt+Shift+↓)', 'Jump to next unread room: ' + picked.room.name + ' (Alt+Shift+↓)'));
}
function jumpToNextNeedsYouRoom() {
 const picked = pickNextNeedsYouRoom(lastMessengerRoomEntries, activeRoomId);
 if (picked.roomId) {
  selectMessengerRoom(picked.roomId);
 } else {
  showToast(t('모든 확인 필요 대화를 확인했습니다', 'All caught up — no other unread rooms'), 'success');
 }
}
if ($('ktmNextUnreadBtn')) {
 $('ktmNextUnreadBtn').addEventListener('click', jumpToNextNeedsYouRoom);
}

function syncR5StaticLang() {
 const setNodeTxt = (id, ko, en) => { setKubBtnLabel(id, t(ko, en)); };
 const setNodeAria = (id, ko, en) => { const n = $(id); if (n) n.setAttribute('aria-label', t(ko, en)); };
 const setNodePh = (id, ko, en) => { const n = $(id); if (n) n.placeholder = t(ko, en); };
 setNodeTxt('boardViewTimeline', '일정', 'Schedule');
 setNodeAria('boardViewTimeline', '일정 보기', 'Schedule view');
 setNodeAria('boardTimelineWrap', '업무 타임라인', 'Task timeline');
 setNodeTxt('activityFeedBtnLabel', '활동', 'Activity');
 setNodeAria('activityFeedBtn', '워크스페이스 활동 피드 열기', 'Open workspace activity feed');
 setNodeTxt('activityFeedTitle', '워크스페이스 활동 피드', 'Workspace Activity Feed');
 setNodeAria('activityFeedCloseBtn', '활동 피드 닫기', 'Close activity feed');
 setNodeTxt('afTabAll', '전체', 'All');
 setNodeTxt('afTabMessages', '메시지', 'Messages');
 setNodeTxt('afTabTasks', '업무', 'Tasks');
 setNodeTxt('afTabApprovals', '승인', 'Approvals');
 setNodeTxt('taskTemplateLbl', '템플릿', 'Template');
 setNodeTxt('taskTemplateSaveBtn', '＋ 템플릿 저장', '+ Save template');
 setNodePh('taskTemplateNameInput', '템플릿 이름 (예: 주간 점검)', 'Template name (e.g. Weekly Check)');
 setNodeTxt('taskTemplateConfirmSaveBtn', '저장', 'Save');
 setNodeTxt('taskTemplateCancelSaveBtn', '취소', 'Cancel');
 setNodePh('ktmGoalInput', '이 대화방의 목표나 고정 공지를 입력하세요…', 'Pin a room goal or announcement…');
 setNodeTxt('ktmGoalSaveBtn', '저장', 'Save');
 setNodeTxt('ktmGoalCancelBtn', '취소', 'Cancel');
 setNodeTxt('ktmGoalClearBtn', '✕ 지우기', '✕ Clear');
 renderKtmGoalBar(activeRoomId);
 updateKtmNextUnreadPill();
 renderActivityFeedIfOpen();
}

// --- Task Board List Pagination Controller ---
// State is declared with var so 40-board-routing.js can safely probe helpers before 60 executes.
var BOARD_LIST_PAGE_SIZE_STORAGE_KEY = 'peers_bridge.boardListPageSize';
function readBoardListPageSizePref() {
 try { return localStorage.getItem(BOARD_LIST_PAGE_SIZE_STORAGE_KEY); } catch { return null; }
}
function persistBoardListPageSizePref(size) {
 try { localStorage.setItem(BOARD_LIST_PAGE_SIZE_STORAGE_KEY, String(size)); } catch {}
}
var boardListPage = 1;
var boardListPageSize = normalizeBoardListPageSize(readBoardListPageSizePref());
var boardListLastFilterKey = '';
function boardListFilterKey() {
 const query = typeof boardSearchQuery !== 'undefined' ? String(boardSearchQuery || '') : '';
 const filter = typeof boardFilter !== 'undefined' ? String(boardFilter || '') : '';
 const assignee = typeof boardAssigneeFilter !== 'undefined' ? String(boardAssigneeFilter || '') : '';
 const status = typeof boardStatusFilter !== 'undefined' ? String(boardStatusFilter || '') : '';
 const flags = [typeof boardHighOnly !== 'undefined' && boardHighOnly ? '1' : '0', typeof boardUnassignedOnly !== 'undefined' && boardUnassignedOnly ? '1' : '0', typeof boardHideDone !== 'undefined' && boardHideDone ? '1' : '0'].join('');
 const multi = typeof boardMultiFilterCriteria !== 'undefined' && boardMultiFilterCriteria ? JSON.stringify(boardMultiFilterCriteria) : '';
 const sort = typeof boardListSort !== 'undefined' && boardListSort ? String(boardListSort.key || '') + '.' + String(boardListSort.dir || '') : '';
 const view = typeof boardViewMode !== 'undefined' ? String(boardViewMode) : '';
 const sortBy = typeof boardSortBy !== 'undefined' ? String(boardSortBy || '') : '';
 return [query, filter, assignee, status, flags, multi, sort, view, sortBy].join('|');
}
// Called from computeBoardContentSig before renderBoard compares signatures, so filter changes reset to page 1.
function boardListPageSig() {
 const key = boardListFilterKey();
 if (key !== boardListLastFilterKey) {
  boardListLastFilterKey = key;
  boardListPage = 1;
 }
 return String(boardListPage || 1) + ':' + String(normalizeBoardListPageSize(boardListPageSize));
}
function setBoardListPage(page) {
 boardListPage = Math.max(1, Math.floor(Number(page) || 1));
 boardListLastFilterKey = boardListFilterKey();
 const wrap = $('boardListWrap');
 if (wrap) wrap.scrollTop = 0;
 renderBoard();
}
function setBoardListPageSize(size) {
 boardListPageSize = normalizeBoardListPageSize(size);
 persistBoardListPageSizePref(boardListPageSize);
 boardListPage = 1;
 boardListLastFilterKey = boardListFilterKey();
 const wrap = $('boardListWrap');
 if (wrap) wrap.scrollTop = 0;
 renderBoard();
}
function paginateBoardList(sorted) {
 const res = sliceBoardListPage(sorted, boardListPage || 1, normalizeBoardListPageSize(boardListPageSize));
 boardListPage = res.meta.page;
 renderBoardListPager(res.meta);
 return res.items;
}
// Deep-link jumps must survive the following renderBoard(): set page and filter key together.
function syncBoardListPageForTask(tid) {
 if (typeof boardViewMode === 'undefined' || boardViewMode !== 'list') return;
 const allTasks = typeof boardTasks === 'function' ? boardTasks() : [];
 const baseVisible = typeof filterBoardTasksWithStatus === 'function'
  ? filterBoardTasksWithStatus(allTasks, {
   assigneeFilter: boardAssigneeFilter,
   highOnly: boardHighOnly,
   unassignedOnly: boardUnassignedOnly,
   hideDone: boardHideDone,
   statusFilter: boardStatusFilter,
   query: boardSearchQuery,
   resolveName: displayName,
  })
  : allTasks;
 const visible = (typeof applyBoardMultiFilter === 'function' && typeof boardMultiFilterCriteria !== 'undefined')
  ? applyBoardMultiFilter(baseVisible, boardMultiFilterCriteria)
  : baseVisible;
 const linkedById = typeof boardLinkedSchedulesByTaskId === 'function' ? boardLinkedSchedulesByTaskId() : null;
 const sorted = typeof sortBoardTasks === 'function'
  ? sortBoardTasks(visible, boardListSort.key, boardListSort.dir, linkedById)
  : visible;
 const targetPage = resolveBoardListPageForTask(sorted, tid, normalizeBoardListPageSize(boardListPageSize));
 if (targetPage != null) {
  boardListPage = targetPage;
  boardListLastFilterKey = boardListFilterKey();
 }
}
function renderBoardListPager(meta) {
 const pager = $('boardListPager');
 if (!pager) return;
 const listMode = typeof boardViewMode === 'undefined' || boardViewMode === 'list';
 if (!listMode || !meta || !(meta.totalItems > 20)) {
  pager.hidden = true;
  pager.replaceChildren();
  return;
 }
 const active = document.activeElement;
 const focusedKey = active && pager.contains && pager.contains(active) && typeof active.getAttribute === 'function'
  ? active.getAttribute('data-pager-key')
  : null;
 pager.replaceChildren();
 pager.hidden = false;
 const left = el('div', 'board-list-pager-left');
 const info = el('span', 'board-list-pager-info', t(
  '총 ' + meta.totalItems + '건 중 ' + meta.startItem + '–' + meta.endItem,
  meta.startItem + '–' + meta.endItem + ' of ' + meta.totalItems
 ));
 left.append(info);
 const sizes = el('div', 'board-list-pager-sizes');
 sizes.setAttribute('role', 'group');
 sizes.setAttribute('aria-label', t('페이지당 행 수', 'Rows per page'));
 for (const sz of [20, 50, 100]) {
  const btn = el('button', 'board-list-pager-size', String(sz));
  btn.type = 'button';
  btn.setAttribute('data-pager-key', 'size-' + sz);
  btn.setAttribute('aria-pressed', String(meta.pageSize === sz));
  btn.setAttribute('aria-label', t(sz + '개씩 보기', 'Show ' + sz + ' rows per page'));
  btn.addEventListener('click', () => setBoardListPageSize(sz));
  sizes.append(btn);
 }
 left.append(sizes);
 const right = el('div', 'board-list-pager-right');
 if (meta.totalPages > 1) {
  const prev = el('button', 'board-list-pager-step', t('이전', 'Prev'));
  prev.type = 'button';
  prev.setAttribute('data-pager-key', 'prev');
  prev.setAttribute('aria-label', t('이전 페이지', 'Previous page'));
  prev.disabled = meta.page <= 1;
  prev.addEventListener('click', () => setBoardListPage(meta.page - 1));
  right.append(prev);
  for (const entry of buildBoardListPageNumbers(meta.page, meta.totalPages)) {
   if (entry === '...') {
    const dots = el('span', 'board-list-pager-dots', '…');
    dots.setAttribute('aria-hidden', 'true');
    right.append(dots);
    continue;
   }
   const pbtn = el('button', 'board-list-pager-page', String(entry));
   pbtn.type = 'button';
   pbtn.setAttribute('data-pager-key', 'page-' + entry);
   if (entry === meta.page) pbtn.setAttribute('aria-current', 'page');
   pbtn.setAttribute('aria-label', t(entry + ' 페이지', 'Page ' + entry));
   pbtn.addEventListener('click', () => setBoardListPage(entry));
   right.append(pbtn);
  }
  const next = el('button', 'board-list-pager-step', t('다음', 'Next'));
  next.type = 'button';
  next.setAttribute('data-pager-key', 'next');
  next.setAttribute('aria-label', t('다음 페이지', 'Next page'));
  next.disabled = meta.page >= meta.totalPages;
  next.addEventListener('click', () => setBoardListPage(meta.page + 1));
  right.append(next);
 }
 pager.append(left, right);
 if (focusedKey) {
  const findKey = key => pager.querySelector('[data-pager-key="' + key + '"]');
  let target = findKey(focusedKey);
  if (!target || target.disabled) {
   const fallbacks = focusedKey.indexOf('page-') === 0
    ? ['page-' + meta.page, 'prev', 'next']
    : ['prev', 'next', 'page-' + meta.page];
   target = null;
   for (const fk of fallbacks) {
    const cand = findKey(fk);
    if (cand && !cand.disabled) { target = cand; break; }
   }
   if (!target) {
    const cur = pager.querySelector('[aria-current="page"]');
    if (cur && !cur.disabled) target = cur;
   }
  }
  if (target && typeof target.focus === 'function') target.focus();
 }
}
// --- Board Badge & Bulk Actions ---
function updateBoardBadge() {
 const badge = $('boardReviewBadge'); if (!badge) return;
 const counts = displayed && displayed.task_counts ? displayed.task_counts : null;
 const reviewCnt = counts ? num(counts.review) : boardTasks().filter(x => x.status === 'review').length;
 const pendingApprovalsCnt = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending').length;
 const total = reviewCnt + pendingApprovalsCnt;
 badge.hidden = total === 0;
 badge.textContent = total > 99 ? '99+' : String(total);
 badge.title = pendingApprovalsCnt > 0
  ? t('확인 필요 업무 ' + reviewCnt + '건 · 승인 대기 ' + pendingApprovalsCnt + '건', reviewCnt + ' review tasks · ' + pendingApprovalsCnt + ' pending approvals')
  : (reviewCnt > 0 ? t('확인 필요 업무 ' + reviewCnt + '건', reviewCnt + ' tasks need review') : '');
 const toggleBtn = $('toggleBoard');
 if (toggleBtn) {
  const base = boardOpen ? t('토폴로지로 돌아가기', 'Back to topology') : t('업무 현황판 열기', 'Open task board');
  toggleBtn.setAttribute('aria-label', total > 0 ? (base + ' (' + total + ')') : base);
 }
}
function renderBoardBulkBar() {
 const table = $('boardListTable');
 if (table && typeof table.querySelector === 'function' && typeof table.querySelectorAll === 'function') {
  const thead = table.querySelector('thead');
  const headCb = thead && typeof thead.querySelector === 'function' ? thead.querySelector('.task-select-cb') : null;
  if (headCb) {
   const rowCbs = [];
   for (const row of table.querySelectorAll('.board-list-row')) {
    const cb = row && typeof row.querySelector === 'function' ? row.querySelector('.task-select-cb') : null;
    if (cb) rowCbs.push(cb);
   }
   const checkedCount = rowCbs.filter(cb => cb.checked).length;
   headCb.checked = rowCbs.length > 0 && checkedCount === rowCbs.length;
   headCb.indeterminate = checkedCount > 0 && checkedCount < rowCbs.length;
  }
 }
 const bar = $('boardBulkBar'), cntEl = $('boardBulkCount');
 if (!bar) return;
 const cnt = selectedTaskIds.size;
 bar.hidden = !boardOpen || cnt === 0;
 if (cntEl) cntEl.textContent = t(cnt + '개 선택됨', cnt + ' selected');
}
async function runBoardBulkOp(opKind, payload) {
 const ids = selectedTaskIds.ids();
 if (!ids.length) return;
 if (opKind === 'delete') {
  const confirmed = window.confirm(t(
   '선택한 업무 ' + ids.length + '건을 모두 삭제할까요?',
   'Delete all ' + ids.length + ' selected tasks?'
  ));
  if (!confirmed) return;
 }
 const barBtns = $('boardBulkBar') ? [...$('boardBulkBar').querySelectorAll('button')] : [];
 for (const b of barBtns) b.disabled = true;
 try {
  const settled = await Promise.allSettled(ids.map(id => {
   if (opKind === 'delete') return api('/api/tasks/' + id, { method: 'DELETE' });
   return api('/api/tasks/' + id, { method: 'PATCH', body: JSON.stringify(payload) });
  }));
  const summary = summarizeBatchResults(settled);
  ids.forEach((id, idx) => {
   if (settled[idx] && settled[idx].status === 'fulfilled') {
    selectedTaskIds.setSelected(id, false);
    if (opKind === 'delete' && ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === id) ceoInboxPinnedTask = null;
    if (opKind === 'delete' && inspectorTaskId === id) closeTaskInspector(false);
    if (opKind === 'delete' && activeRoomId === 'task:' + id) activeRoomId = 'direct:hubbot';
   }
  });
  await refresh();
  renderBoard();
  const msg = summary.failed > 0
   ? t('일괄 작업 완료: 성공 ' + summary.ok + '건 · 실패 ' + summary.failed + '건', 'Batch done: ' + summary.ok + ' succeeded, ' + summary.failed + ' failed')
   : t('선택한 ' + summary.ok + '건 처리 완료', 'Updated ' + summary.ok + ' task(s)');
  showToast(msg, summary.failed > 0 ? 'warn' : 'success');
 } finally {
  for (const b of barBtns) b.disabled = false;
 }
}
if ($('boardBulkBar')) {
 for (const btn of $('boardBulkBar').querySelectorAll('button[data-bulk-status]')) {
  btn.addEventListener('click', () => { void runBoardBulkOp('patch', { status: btn.dataset.bulkStatus }); });
 }
 for (const btn of $('boardBulkBar').querySelectorAll('button[data-bulk-prio]')) {
  btn.addEventListener('click', () => { void runBoardBulkOp('patch', { priority: btn.dataset.bulkPrio }); });
 }
}
if ($('bulkDeleteBtn')) $('bulkDeleteBtn').addEventListener('click', () => { void runBoardBulkOp('delete', null); });
if ($('bulkClearBtn')) $('bulkClearBtn').addEventListener('click', () => { selectedTaskIds.clear(); renderBoard(); });
// --- End Board Badge & Bulk Actions ---
