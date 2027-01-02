// --- W4: Collapsible In-Room Message Search ---
function syncKtmRoomSearchHighlights(shouldScroll = false) {
 const log = $('ktmLog'), cnt = $('ktmRoomSearchCount');
 if (!log) return;
 const bubbles = [...log.querySelectorAll('.kt-bubble')];
 for (const b of bubbles) b.classList.remove('kt-search-hit', 'kt-search-current');
 const q = ktmRoomSearchState.open ? ktmRoomSearchState.query.trim().toLowerCase() : '';
 if (!q) {
  ktmRoomSearchState.matchIds = [];
  ktmRoomSearchState.index = 0;
  if (cnt) cnt.textContent = '0 / 0';
  return;
 }
 const hits = [];
 for (const b of bubbles) {
  if (text(b.textContent).toLowerCase().includes(q)) {
   b.classList.add('kt-search-hit');
   hits.push(b);
  }
 }
 ktmRoomSearchState.matchIds = hits.map((b, i) => b.dataset.msgId || ('hit-' + i));
 if (!hits.length) {
  ktmRoomSearchState.index = 0;
  if (cnt) cnt.textContent = '0 / 0';
  return;
 }
 ktmRoomSearchState.index = ((ktmRoomSearchState.index % hits.length) + hits.length) % hits.length;
 const cur = hits[ktmRoomSearchState.index];
 if (cur) {
  cur.classList.add('kt-search-current');
  if (shouldScroll && typeof cur.scrollIntoView === 'function') {
   cur.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
 }
 if (cnt) cnt.textContent = (ktmRoomSearchState.index + 1) + ' / ' + hits.length;
}
function openKtmRoomSearch() {
 const bar = $('ktmRoomSearchBar'), input = $('ktmRoomSearchInput'), toggle = $('ktmRoomSearchToggle');
 if (!bar || !input) return;
 ktmRoomSearchState.open = true;
 bar.hidden = false;
 if (toggle) toggle.setAttribute('aria-expanded', 'true');
 syncKtmRoomSearchHighlights(true);
 input.focus();
 input.select();
}
function closeKtmRoomSearch(restoreFocus = true) {
 const bar = $('ktmRoomSearchBar'), input = $('ktmRoomSearchInput'), toggle = $('ktmRoomSearchToggle');
 ktmRoomSearchState.open = false;
 ktmRoomSearchState.query = '';
 ktmRoomSearchState.index = 0;
 ktmRoomSearchState.matchIds = [];
 if (input) input.value = '';
 if (bar) bar.hidden = true;
 if (toggle) toggle.setAttribute('aria-expanded', 'false');
 syncKtmRoomSearchHighlights(false);
 if (restoreFocus && $('ktmInput') && $('messengerDialog') && $('messengerDialog').open && roomConfig(activeRoomId).type !== 'history') {
  $('ktmInput').focus();
 }
}
function stepKtmRoomSearch(delta) {
 const log = $('ktmLog');
 if (!log || !ktmRoomSearchState.open) return;
 const hits = [...log.querySelectorAll('.kt-bubble.kt-search-hit')];
 if (!hits.length) { syncKtmRoomSearchHighlights(false); return; }
 ktmRoomSearchState.index = (ktmRoomSearchState.index + delta + hits.length) % hits.length;
 syncKtmRoomSearchHighlights(true);
}
if ($('ktmRoomSearchToggle')) {
 $('ktmRoomSearchToggle').addEventListener('click', () => {
  if (ktmRoomSearchState.open) closeKtmRoomSearch(true);
  else openKtmRoomSearch();
 });
}
if ($('ktmRoomSearchInput')) {
 const ktmRoomSearchDebounce = createDebouncedInputHandler(() => {
  if (!ktmRoomSearchState.open) return;
  ktmRoomSearchState.query = $('ktmRoomSearchInput').value;
  ktmRoomSearchState.index = 0;
  syncKtmRoomSearchHighlights(true);
 }, 120);
 $('ktmRoomSearchInput').addEventListener('input', () => ktmRoomSearchDebounce.trigger(!$('ktmRoomSearchInput').value));
 $('ktmRoomSearchInput').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.isComposing) {
   event.preventDefault();
   ktmRoomSearchDebounce.flush();
   stepKtmRoomSearch(event.shiftKey ? -1 : 1);
  } else if (event.key === 'Escape') {
   event.preventDefault();
   event.stopPropagation();
   ktmRoomSearchDebounce.cancel();
   closeKtmRoomSearch(true);
  }
 });
}
if ($('ktmRoomSearchPrev')) $('ktmRoomSearchPrev').addEventListener('click', () => stepKtmRoomSearch(-1));
if ($('ktmRoomSearchNext')) $('ktmRoomSearchNext').addEventListener('click', () => stepKtmRoomSearch(1));
if ($('ktmRoomSearchClose')) $('ktmRoomSearchClose').addEventListener('click', () => closeKtmRoomSearch(true));
let ktmGroupColorSelection = 'auto';
function currentTopicColorForRoom(roomId) {
 const room = (Array.isArray(customRooms) ? customRooms : []).find(r => r && r.id === roomId)
  || ((displayed && Array.isArray(displayed.rooms)) ? displayed.rooms.find(r => r && r.id === roomId) : null);
 return normalizeTopicColorId(room && room.color);
}
function renderKtmGroupColorPicker(roomIdToEdit) {
 const box = $('ktmGroupColorPicker');
 if (!box) return;
 const initial = roomIdToEdit ? (currentTopicColorForRoom(roomIdToEdit) || 'auto') : 'auto';
 ktmGroupColorSelection = initial;
 box.dataset.initial = initial;
 box.dataset.selected = initial;
 box.replaceChildren();
 const preferKo = (typeof lang !== 'undefined' ? lang : (document.documentElement.lang || 'ko')) !== 'en';
 const makeSwatch = (id, label, isAuto) => {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'ktm-color-swatch' + (isAuto ? ' is-auto' : '');
  b.dataset.colorId = id;
  b.setAttribute('role', 'radio');
  b.setAttribute('aria-checked', String(id === initial));
  b.setAttribute('aria-label', label);
  b.title = label;
  if (isAuto) b.textContent = t('자동', 'Auto');
  b.addEventListener('click', () => {
   ktmGroupColorSelection = id;
   box.dataset.selected = id;
   for (const sw of box.querySelectorAll('.ktm-color-swatch')) sw.setAttribute('aria-checked', String(sw.dataset.colorId === id));
  });
  return b;
 };
 box.append(makeSwatch('auto', preferKo ? '자동 색상' : 'Auto color', true));
 for (const meta of TOPIC_COLOR_PALETTE) box.append(makeSwatch(meta.id, preferKo ? meta.labelKo : meta.labelEn, false));
}
if ($('ktmGroupEditor') && typeof MutationObserver === 'function') {
 new MutationObserver(() => {
  if ($('ktmGroupEditor').hidden) return;
  renderKtmGroupColorPicker(editingGroupId);
 }).observe($('ktmGroupEditor'), { attributes: true, attributeFilter: ['hidden'] });
}
$('ktmNewGroup').addEventListener('click', () => showGroupEditor(null,[]));
$('ktmGroupCancel').addEventListener('click',hideGroupEditor);
$('ktmPickOnline').addEventListener('click',() => {
 const onlineSet = new Set(assignableBotsWithHubBot().filter(online).map(p => p.id));
 for (const cb of $('ktmMemberPicks').querySelectorAll('input[type=checkbox]')) cb.checked = onlineSet.has(cb.value);
});
$('ktmGroupSave').addEventListener('click',async () => {
 const members = [...$('ktmMemberPicks').querySelectorAll('input[type=checkbox]:checked')].map(cb => cb.value);
 if (!members.length) { status('ktmStatus',t('최소 1개 이상의 봇을 선택하세요.','Select at least one bot.')); return; }
 const bot_relay = Boolean($('ktmGroupBotRelay') && $('ktmGroupBotRelay').checked);
 if (bot_relay && members.length < 2) { status('ktmStatus',t('봇끼리 단톡방은 최소 2개 이상의 봇을 선택하세요.','Select at least 2 bots for a Bot-to-Bot Group.')); return; }
 status('ktmStatus','');
 const name = $('ktmGroupName').value.trim();
 if (members.length === 1 && !editingGroupId) { selectMessengerRoom('direct:' + members[0]); return; }
 const targetEditId = editingGroupId;
 const roomId = targetEditId || ('grp:' + Date.now().toString(36));
 const existsInCustom = Boolean(targetEditId && customRooms.some(r => r.id === targetEditId));
 const colorPicker = $('ktmGroupColorPicker');
 const colorChoice = (colorPicker && colorPicker.dataset.selected) || ktmGroupColorSelection || 'auto';
 const initialColor = (colorPicker && colorPicker.dataset.initial) || 'auto';
 const colorChanged = colorChoice !== initialColor;
 if (existsInCustom) {
  customRooms = customRooms.map(r => r.id === targetEditId ? {...r,name,members,bot_relay,color:normalizeTopicColorId(colorChoice) || r.color || null} : r);
  activeRoomId = targetEditId;
 } else {
  customRooms = [{id:roomId,name,members,bot_relay,color:normalizeTopicColorId(colorChoice)},...customRooms];
  activeRoomId = roomId;
 }
 saveCustomRooms(); syncRoomDraftOnSwitch(activeRoomId); hideGroupEditor(); renderMessenger(true);
 try {
  if (existsInCustom) {
   const patchBody = {name,members,bot_relay};
   if (colorChanged) patchBody.color = colorChoice;
   await api('/api/rooms/' + encodeURIComponent(targetEditId), {method:'PATCH', body:JSON.stringify(patchBody)});
  } else {
   await api('/api/rooms', {method:'POST', body:JSON.stringify({id:roomId,name,members,bot_relay,color:colorChoice})});
  }
 } catch (error) {
  status('ktmStatus', error.message);
 }
});
$('ktmTaskBoardBtn').addEventListener('click',() => {
 const cfg = roomConfig(activeRoomId);
 if (!cfg || !cfg.isTaskRoom || !cfg.taskId) return;
 const tid = cfg.taskId;
 cancelInlineRename();
 closeMessengerIfOpenForNav();
 openTaskOnBoard(tid);
});
if ($('ktmHideTaskRoomBtn')) {
 $('ktmHideTaskRoomBtn').addEventListener('click', () => {
  const cfg = roomConfig(activeRoomId);
  if (!cfg || !isTaskRoomHiddenCandidate(cfg.id, cfg.task)) return;
  if (isTaskRoomHiddenInSidebar(cfg.id, cfg.task)) restoreCompletedTaskRoom(cfg.id);
  else hideCompletedTaskRoom(cfg.id);
 });
}
if ($('ktmArchiveGroupRoomBtn')) {
 $('ktmArchiveGroupRoomBtn').addEventListener('click', () => {
  const cfg = roomConfig(activeRoomId);
  if (!cfg || !ARCHIVED_GROUP_ROOM_ID_RE.test(text(cfg.id).trim())) return;
  if (isGroupRoomArchived(cfg.id)) restoreArchivedGroupRoom(cfg.id);
  else archiveGroupRoom(cfg.id);
 });
}
if ($('ktmConfirmTaskDoneBtn')) {
 $('ktmConfirmTaskDoneBtn').addEventListener('click', () => { confirmTaskDoneFromHeader(); });
}
$('ktmInviteBtn').addEventListener('click',() => {
 const cfg = roomConfig(activeRoomId);
 if (cfg.type === 'group') showGroupEditor(cfg.id, cfg.members);
 else if (cfg.type === 'direct' || cfg.type === 'peer_pair') showGroupEditor(null,cfg.members);
});
if ($('ktmSplitTopicBtn')) {
 $('ktmSplitTopicBtn').addEventListener('click', () => {
  openSplitTopicDialog({ roomId: activeRoomId, triggerEl: $('ktmSplitTopicBtn') });
 });
}
$('ktmDeleteRoomBtn').addEventListener('click',async () => {
 const targetId = activeRoomId;
 customRooms = customRooms.filter(r => r.id !== targetId);
 draftStore.remove(targetId);
 if (ktmDraftRoomId === targetId) { ktmDraftRoomId = null; if ($('ktmInput')) { $('ktmInput').value = ''; if (typeof syncKtmInputHeight === 'function') syncKtmInputHeight(); } }
 saveCustomRooms(); selectMessengerRoom('all');
 if (targetId && (targetId.startsWith('grp:') || targetId.startsWith('task:'))) {
  try {
   await api('/api/rooms/' + encodeURIComponent(targetId), {method:'DELETE'});
  } catch (error) {
   status('ktmStatus', error.message);
  }
 }
});
for (const btn of $('ktmScopeWrap').querySelectorAll('button')) btn.addEventListener('click',() => { allRoomScope = btn.dataset.scope === 'all' ? 'all' : 'online'; renderMessengerMain(false); });
let ktmScrollBtnRoomId = '';
let ktmScrollBtnLatestId = 0;
let ktmScrollBtnPendingNew = 0;
function updateKtmScrollBottomBtn() {
 const log = $('ktmLog'), btn = $('ktmScrollBottomBtn'), badge = $('ktmScrollBottomBadge');
 if (!log || !btn) return;
 const dist = log.scrollHeight - log.scrollTop - log.clientHeight;
 const show = dist > 120;
 btn.hidden = !show;
 if (!show) ktmScrollBtnPendingNew = 0;
 if (badge) {
  badge.hidden = !show || ktmScrollBtnPendingNew <= 0;
  if (!badge.hidden) badge.textContent = ktmScrollBtnPendingNew > 99 ? '99+' : String(ktmScrollBtnPendingNew);
 }
}
function syncKtmScrollBottomState(roomId, latestId, atBottom) {
 if (roomId !== ktmScrollBtnRoomId) {
  ktmScrollBtnRoomId = roomId;
  ktmScrollBtnLatestId = latestId || 0;
  ktmScrollBtnPendingNew = 0;
 } else if (latestId > ktmScrollBtnLatestId) {
  if (!atBottom) ktmScrollBtnPendingNew += 1;
  ktmScrollBtnLatestId = latestId;
 }
 if (atBottom) ktmScrollBtnPendingNew = 0;
 updateKtmScrollBottomBtn();
}
$('ktmScrollBottomBtn').addEventListener('click',() => {
 const log = $('ktmLog');
 if (!log) return;
 ktmScrollBtnPendingNew = 0;
 log.scrollTo({top: log.scrollHeight, behavior: 'smooth'});
 updateKtmScrollBottomBtn();
});
$('ktmLog').addEventListener('scroll',() => {
 const log = $('ktmLog');
 if (!log) return;
 updateKtmScrollBottomBtn();
 if (log.scrollTop > 80) return;
 if (log.scrollHeight <= log.clientHeight + 8) return;
 const meta = roomHistoryMeta.get(activeRoomId);
 if (meta && meta.fullLoaded && meta.hasMore && !meta.loadingMore) loadOlderRoomHistory(activeRoomId);
},{passive:true});
$('ktmCreateMe').addEventListener('click',async () => {
 const btn = $('ktmCreateMe'); btn.disabled = true; status('ktmStatus','');
 try {
  await api('/api/peers',{method:'POST',body:JSON.stringify({alias:'Me',role:'human',summary:'Operator (Human)'})});
  await refresh(); renderMessenger(true);
 } catch (error) { status('ktmStatus',error.message); } finally { btn.disabled = false; }
});
$('ktmAttachBtn').addEventListener('click',() => $('ktmFileInput').click());
$('ktmFileInput').addEventListener('change',event => {
 addKtmFiles(event.target.files);
 event.target.value = '';
});
let ktmReplyTo = null;
async function copyPlainText(value, btn) {
 const raw = text(value);
 let ok = false;
 try { await navigator.clipboard.writeText(raw); ok = true; } catch {
  try {
   const ta = document.createElement('textarea');
   ta.value = raw; ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
   document.body.append(ta); ta.select(); ok = document.execCommand('copy'); ta.remove();
  } catch {}
 }
 if (btn) {
  const lbl = typeof btn.querySelector === 'function' ? (btn.querySelector('.kub-lbl') || btn) : btn;
  const prev = btn.dataset.origLabel || (lbl ? lbl.textContent : btn.textContent);
  btn.dataset.origLabel = prev;
  setKubBtnLabel(btn, ok ? t('복사됨 ✓','Copied ✓') : t('복사 실패','Copy failed'));
  btn.classList.toggle('copied', ok);
  clearTimeout(btn._copyTimer);
  btn._copyTimer = setTimeout(() => { setKubBtnLabel(btn, prev); btn.classList.remove('copied'); }, 1200);
 }
 showToast(ok ? t('복사됨', 'Copied') : t('복사 실패', 'Copy failed'), ok ? 'success' : 'warn');
 return ok;
}
function setKtmReply(target) {
 ktmReplyTo = target && target.id ? target : null;
 const bar = $('ktmReplyBar'); if (!bar) return;
 if (!ktmReplyTo) { bar.hidden = true; updateKtmTargetSummary(); return; }
 const cfg = roomConfig(activeRoomId);
 const scopedPeer = resolveReplyTargetPeerId(ktmReplyTo, cfg);
 const isGroupScoped = !!scopedPeer && (cfg.type === 'group' || cfg.type === 'all' || cfg.type === 'peer_pair');
 $('ktmReplyWho').textContent = isGroupScoped
  ? t((ktmReplyTo.senderName || '메시지') + '에게만 답장', 'Replying only to ' + (ktmReplyTo.senderName || 'message'))
  : t((ktmReplyTo.senderName || '메시지') + '에게 답장', 'Replying to ' + (ktmReplyTo.senderName || 'message'));
 $('ktmReplyPrev').textContent = clipText(text(ktmReplyTo.text).replace(/\s+/g,' '), 70);
 bar.hidden = false;
 updateKtmTargetSummary(cfg);
 $('ktmInput').focus();
}
function clearKtmReply() {
 ktmReplyTo = null;
 const bar = $('ktmReplyBar'); if (bar) bar.hidden = true;
 updateKtmTargetSummary();
}
let ktmRoomOpenNonce = 0;
let ktmUnansweredAutoJumpedNonce = -1;
let ktmPendingExplicitJumpUntil = 0;
let ktmUnansweredJumpState = { roomId: '', ids: [], index: -1, hiddenNonce: -1, forceJumpOnHistoryLoad: false };
function renderKtmUnansweredJumpBar(cfg, unansweredIds) {
 const bar = $('ktmUnansweredJumpBar'), btn = $('ktmUnansweredJumpBtn');
 if (!bar || !btn) return;
 const roomId = cfg && cfg.id ? cfg.id : activeRoomId;
 const ids = Array.isArray(unansweredIds) ? unansweredIds : (ktmUnansweredJumpState.roomId === roomId ? ktmUnansweredJumpState.ids : []);
 if (ktmUnansweredJumpState.roomId !== roomId) {
  ktmUnansweredJumpState = { roomId, ids: ids.slice(), index: -1, hiddenNonce: -1, forceJumpOnHistoryLoad: false };
 } else {
  ktmUnansweredJumpState.ids = ids.slice();
  if (ktmUnansweredJumpState.index >= ids.length) ktmUnansweredJumpState.index = ids.length ? 0 : -1;
 }
 const dismissed = ktmUnansweredJumpState.hiddenNonce === ktmRoomOpenNonce;
 bar.hidden = !ids.length || dismissed;
 if (!ids.length) return;
 setKubBtnLabel(btn, formatUnansweredJumpLabel(ids.length, ktmUnansweredJumpState.index, lang));
 btn.setAttribute('aria-label', t('봇 답장 대기 메시지로 이동 (' + ids.length + '건)', 'Jump to message awaiting bot reply (' + ids.length + ')'));
 setKubBtnLabel('ktmUnansweredJumpDismissBtn', t('해제', 'Clear'));
}
function unansweredMsgIdsForItem(item) {
 const out = [];
 const seen = new Set();
 const pushId = rawId => {
  const n = Number(rawId);
  if (!Number.isFinite(n) || n <= 0) return;
  const k = String(n);
  if (seen.has(k)) return;
  seen.add(k);
  out.push(n);
 };
 if (item && Array.isArray(item.recipients)) {
  const now = Date.now();
  for (const rec of item.recipients) {
   if (!rec || !rec.delivered || rec.replied_at || isUnansweredCleared(item, rec)) continue;
   const target = peers().find(p => p.id === rec.id);
   if (!target || isHuman(target)) continue;
   const stamp = Date.parse(rec.sent_at || item.sent_at || '');
   if (!Number.isFinite(stamp) || now - stamp < UNANSWERED_UI_THRESHOLD_MS) continue;
   if (rec.msg_id != null) pushId(rec.msg_id);
  }
 }
 if (!out.length && item) {
  if (Array.isArray(item.ids) && item.ids.length) item.ids.forEach(pushId);
  else if (item.id != null) pushId(item.id);
 }
 return out;
}
async function clearUnansweredMessages({ ids = [], roomId = '', peerId = '', scope = 'room', triggerBtn = null } = {}) {
 const numericIds = [];
 const idSeen = new Set();
 for (const rawId of (Array.isArray(ids) ? ids : [])) {
  const n = Number(rawId);
  if (!Number.isFinite(n) || n <= 0) continue;
  const k = String(n);
  if (idSeen.has(k)) continue;
  idSeen.add(k);
  numericIds.push(n);
 }
 const payload = {};
 if (numericIds.length) payload.ids = numericIds;
 if (roomId) payload.room_id = roomId;
 if (peerId) payload.peer_id = peerId;
 if (!payload.ids && !payload.room_id && !payload.peer_id) return;

 const nowIso = new Date().toISOString();
 const addedLocalIds = [];
 for (const k of idSeen) {
  if (!localClearedUnansweredIds.has(k)) {
   localClearedUnansweredIds.add(k);
   addedLocalIds.push(k);
  }
 }
 const prevMsgClearedMap = new Map();
 const touchedPeerDeltas = new Map();
 const countedMsgIds = new Set();
 const matchesClearTarget = m => {
  if (!m || typeof m !== 'object') return false;
  if (m.id != null && idSeen.has(String(m.id))) return true;
  if (scope === 'room' && peerId && delivered(m) && !m.replied_at && !m.unanswered_cleared_at) {
   const targetId = linkEndpointId(m.to_id);
   if (targetId === peerId) {
    const stamp = Date.parse(m.sent_at || '');
    if (Number.isFinite(stamp) && Date.now() - stamp >= UNANSWERED_UI_THRESHOLD_MS) return true;
   }
  }
  return false;
 };
 const markList = list => {
  if (!Array.isArray(list)) return;
  for (const m of list) {
   if (!matchesClearTarget(m)) continue;
   if (!prevMsgClearedMap.has(m)) prevMsgClearedMap.set(m, m.unanswered_cleared_at ?? null);
   const wasCleared = Boolean(m.unanswered_cleared_at);
   m.unanswered_cleared_at = nowIso;
   if (m.id != null) {
    const k = String(m.id);
    if (!localClearedUnansweredIds.has(k)) {
     localClearedUnansweredIds.add(k);
     addedLocalIds.push(k);
    }
    if (!wasCleared && !m.replied_at && delivered(m) && !countedMsgIds.has(k)) {
     countedMsgIds.add(k);
     const toPeer = linkEndpointId(m.to_id);
     if (toPeer) touchedPeerDeltas.set(toPeer, (touchedPeerDeltas.get(toPeer) || 0) + 1);
    }
   }
  }
 };
 if (displayed && Array.isArray(displayed.recent_messages)) markList(displayed.recent_messages);
 if (latest && Array.isArray(latest.recent_messages)) markList(latest.recent_messages);
 for (const cachedList of roomHistoryCache.values()) markList(cachedList);

 const prevPeerCounts = new Map();
 const updatePeerList = list => {
  if (!Array.isArray(list)) return;
  for (const p of list) {
   if (!p || isHuman(p) || prevPeerCounts.has(p)) continue;
   const delta = touchedPeerDeltas.get(p.id) || 0;
   const isDirectRoomTarget = scope === 'room' && peerId && p.id === peerId;
   if (!isDirectRoomTarget && delta <= 0) continue;
   prevPeerCounts.set(p, {
    unanswered_count: p.unanswered_count,
    oldest_unanswered_at: p.oldest_unanswered_at,
   });
   const cur = Math.max(0, Math.floor(Number(p.unanswered_count) || 0));
   const nextCnt = isDirectRoomTarget ? 0 : Math.max(0, cur - delta);
   p.unanswered_count = nextCnt;
   if (nextCnt <= 0) p.oldest_unanswered_at = null;
  }
 };
 if (displayed && Array.isArray(displayed.peers)) updatePeerList(displayed.peers);
 if (latest && Array.isArray(latest.peers)) updatePeerList(latest.peers);

 const prevHiddenNonce = ktmUnansweredJumpState.hiddenNonce;
 if (scope === 'room') {
  ktmUnansweredJumpState.hiddenNonce = ktmRoomOpenNonce;
  if ($('ktmUnansweredJumpBar')) $('ktmUnansweredJumpBar').hidden = true;
 }
 if (triggerBtn) triggerBtn.disabled = true;
 renderMessengerSidebar();
 renderMessengerMain(false, true);
 if (typeof render === 'function') render();

 try {
  const res = await api('/api/messages/clear-unanswered', {
   method: 'POST',
   body: JSON.stringify(payload),
  });
  const clearedAt = (res && res.cleared_at) || nowIso;
  for (const m of prevMsgClearedMap.keys()) m.unanswered_cleared_at = clearedAt;
  const fallbackCount = Math.max(numericIds.length, countedMsgIds.size);
  const clearedCount = (res && res.cleared != null && Number.isFinite(Number(res.cleared)))
   ? Math.max(0, Math.floor(Number(res.cleared)))
   : fallbackCount;
  showToast(
   clearedCount > 0
    ? t('봇 답장 대기 ' + clearedCount + '건을 영구 해제했습니다', 'Cleared ' + clearedCount + ' waiting-on-bot notice(s)')
    : t('봇 답장 대기 표시를 영구 해제했습니다', 'Cleared waiting-on-bot notices'),
   'success'
  );
  refresh().catch(() => {});
 } catch (err) {
  for (const k of addedLocalIds) localClearedUnansweredIds.delete(k);
  for (const [m, prevVal] of prevMsgClearedMap.entries()) m.unanswered_cleared_at = prevVal;
  for (const [p, prevPeer] of prevPeerCounts.entries()) {
   p.unanswered_count = prevPeer.unanswered_count;
   p.oldest_unanswered_at = prevPeer.oldest_unanswered_at;
  }
  ktmUnansweredJumpState.hiddenNonce = prevHiddenNonce;
  renderMessengerSidebar();
  renderMessengerMain(false, true);
  if (typeof render === 'function') render();
  showToast(
   t('봇 답장 대기 해제 실패: ' + text(err && err.message || err), 'Failed to clear waiting-on-bot notice: ' + text(err && err.message || err)),
   'error',
   {
    label: t('다시 시도', 'Retry'),
    onClick: () => { void clearUnansweredMessages({ ids: numericIds, roomId, peerId, scope, triggerBtn: null }); },
   }
  );
 } finally {
  if (triggerBtn) triggerBtn.disabled = false;
 }
}
function jumpToUnansweredMessage(msgId, opts = {}) {
 if (msgId == null || msgId === '') return false;
 const cfg = roomConfig(activeRoomId);
 const timeline = Array.isArray(lastRenderedRoomTimeline) ? lastRenderedRoomTimeline : [];
 if (cfg && cfg.id && timeline.length) {
  let listForSlice = timeline;
  if (typeof ktmReactionFilterOnly !== 'undefined' && ktmReactionFilterOnly && typeof msgReactionsStore !== 'undefined' && msgReactionsStore) {
   const filtered = timeline.filter(it => it && it.id != null && msgReactionsStore.hasAny(it.id));
   const inFiltered = filtered.some(it => String(it.id) === String(msgId) || (Array.isArray(it.ids) && it.ids.some(x => String(x) === String(msgId))));
   if (!inFiltered) {
    ktmReactionFilterOnly = false;
    if ($('ktmReactionFilterBtn')) $('ktmReactionFilterBtn').setAttribute('aria-pressed', 'false');
    renderMessengerMain(false, true);
   } else {
    listForSlice = filtered;
   }
  }
  const curLimit = (typeof roomWindowLimits !== 'undefined' && roomWindowLimits && roomWindowLimits.get(cfg.id)) || 120;
  const exp = computeExpandedWindowLimit(listForSlice, msgId, curLimit, 120);
  if (exp.found && exp.expanded && typeof roomWindowLimits !== 'undefined' && roomWindowLimits) {
   roomWindowLimits.set(cfg.id, exp.requiredLimit);
   renderMessengerMain(false, true);
  }
 }
 return jumpToMessageBubble(msgId, opts);
}
function maybeAutoJumpToUnanswered(cfg, timeline, unansweredIds) {
 if (!cfg || cfg.type === 'history') return false;
 if (ktmUnansweredAutoJumpedNonce === ktmRoomOpenNonce) return false;
 if (Date.now() < ktmPendingExplicitJumpUntil) {
  ktmUnansweredAutoJumpedNonce = ktmRoomOpenNonce;
  return false;
 }
 const hasActiveOverlay = (typeof ktmRoomSearchState !== 'undefined' && ktmRoomSearchState && ktmRoomSearchState.open)
  || Boolean($('ktmBookmarksPopover') && !$('ktmBookmarksPopover').hidden)
  || Boolean($('ktmThreadDrawer') && !$('ktmThreadDrawer').hidden);
 if (hasActiveOverlay) return false;
 const ids = Array.isArray(unansweredIds) ? unansweredIds : [];
 if (ids.length > 0) {
  ktmUnansweredAutoJumpedNonce = ktmRoomOpenNonce;
  ktmUnansweredJumpState.index = 0;
  renderKtmUnansweredJumpBar(cfg, ids);
  jumpToUnansweredMessage(ids[0], { fromAutoJump: true });
  return true;
 }
 const hasPeerUnanswered = Array.isArray(cfg.members) && cfg.members.some(pid => {
  const p = peers().find(x => x && x.id === pid);
  return p && !isHuman(p) && Math.floor(Number(p.unanswered_count) || 0) > 0;
 });
 if (hasPeerUnanswered || ktmUnansweredJumpState.forceJumpOnHistoryLoad) {
  const histMeta = roomHistoryMeta.get(cfg.id);
  if (!histMeta || !histMeta.fullLoaded || histMeta.loadingMore) return false;
  if (histMeta.hasMore && (histMeta.pagesLoaded || 1) < 5) {
   loadOlderRoomHistory(cfg.id);
   return false;
  }
 }
 ktmUnansweredAutoJumpedNonce = ktmRoomOpenNonce;
 return false;
}
// Opens a room at the "여기까지 읽었습니다" divider. One decision per room open
// (room id + open nonce), so SSE repaints never drag the reader back up.
let ktmUnreadScrollLandedKey = '';
let ktmUnreadScrollDidLand = false;
function ktmUnreadScrollOpenKey(roomId) {
 return String(roomId) + '#' + String(typeof ktmRoomOpenNonce === 'number' ? ktmRoomOpenNonce : 0);
}
function resetKtmUnreadScrollLanded() {
 ktmUnreadScrollLandedKey = '';
 ktmUnreadScrollDidLand = false;
}
// Sending clears the divider while the room stays open: mark this open as
// decided so the send repaint goes to the bottom, not back to the divider.
function latchKtmUnreadScrollLanded(roomId) {
 ktmUnreadScrollLandedKey = ktmUnreadScrollOpenKey(roomId);
 ktmUnreadScrollDidLand = false;
}
function isKtmUnreadScrollLanded(roomId) {
 return ktmUnreadScrollDidLand && ktmUnreadScrollLandedKey === ktmUnreadScrollOpenKey(roomId);
}
function maybeScrollToUnreadDividerOnOpen(cfg, log, scrollToBottom, didAutoJump) {
 if (!scrollToBottom || !cfg || !cfg.id || !log) return false;
 const openKey = ktmUnreadScrollOpenKey(cfg.id);
 if (ktmUnreadScrollLandedKey === openKey) return false;
 ktmUnreadScrollLandedKey = openKey;
 ktmUnreadScrollDidLand = false;
 if (didAutoJump) return false;
 const divider = typeof log.querySelector === 'function' ? log.querySelector('.kt-unread-divider') : null;
 if (!divider) return false;
 let rawTop;
 if (typeof log.getBoundingClientRect === 'function' && typeof divider.getBoundingClientRect === 'function') {
  rawTop = log.scrollTop + (divider.getBoundingClientRect().top - log.getBoundingClientRect().top) - 12;
 } else if (typeof divider.offsetTop === 'number' && Number.isFinite(divider.offsetTop)) {
  rawTop = divider.offsetTop - 12;
 } else return false;
 const maxTop = Math.max(0, (log.scrollHeight || 0) - (log.clientHeight || 0));
 log.scrollTop = Math.max(0, Math.min(maxTop, rawTop));
 ktmUnreadScrollDidLand = true;
 return true;
}
if ($('ktmUnansweredJumpBtn')) {
 $('ktmUnansweredJumpBtn').addEventListener('click', () => {
  const ids = ktmUnansweredJumpState.ids || [];
  if (!ids.length) return;
  const nextIdx = nextUnansweredJumpIndex(ktmUnansweredJumpState.index, ids.length);
  if (nextIdx < 0) return;
  ktmUnansweredJumpState.index = nextIdx;
  renderKtmUnansweredJumpBar(roomConfig(activeRoomId), ids);
  jumpToUnansweredMessage(ids[nextIdx]);
 });
}
if ($('ktmUnansweredJumpDismissBtn')) {
 $('ktmUnansweredJumpDismissBtn').addEventListener('click', () => {
  const cfg = roomConfig(activeRoomId);
  const jumpIds = Array.isArray(ktmUnansweredJumpState.ids) ? ktmUnansweredJumpState.ids : [];
  const jumpSet = new Set(jumpIds.map(x => String(x)));
  const expandedIds = [];
  const timeline = Array.isArray(lastRenderedRoomTimeline) ? lastRenderedRoomTimeline : [];
  for (const it of timeline) {
   if (!it) continue;
   const hit = (it.id != null && jumpSet.has(String(it.id)))
    || (Array.isArray(it.ids) && it.ids.some(x => jumpSet.has(String(x))));
   if (hit) expandedIds.push(...unansweredMsgIdsForItem(it));
  }
  for (const id of jumpIds) expandedIds.push(id);
  const directPeerId = cfg && cfg.type === 'direct' && Array.isArray(cfg.members) && cfg.members.length === 1 ? cfg.members[0] : '';
  const roomId = cfg && cfg.id && cfg.type !== 'history' ? cfg.id : '';
  void clearUnansweredMessages({
   ids: expandedIds,
   roomId,
   peerId: directPeerId,
   scope: 'room',
   triggerBtn: $('ktmUnansweredJumpDismissBtn'),
  });
 });
}
if ($('ktmStatusDismissBtn')) {
 $('ktmStatusDismissBtn').addEventListener('click', () => {
  status('ktmStatus', '');
  const inp = $('ktmInput');
  if (inp && typeof inp.focus === 'function') inp.focus();
 });
}
function jumpToMessageBubble(msgId, opts = {}) {
 if (!(opts && opts.fromAutoJump)) {
  ktmPendingExplicitJumpUntil = Date.now() + 600;
  ktmUnansweredAutoJumpedNonce = ktmRoomOpenNonce;
 }
 const log = $('ktmLog'); if (!log || !msgId) return false;
 const targetStr = String(msgId);
 const found = [...log.querySelectorAll('.kt-bubble')].find(el => {
  if (el.dataset.msgId === targetStr) return true;
  return el.dataset.msgIds ? el.dataset.msgIds.split(',').includes(targetStr) : false;
 });
 if (!found) return false;
 const reduceMotion = (typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  || (typeof document !== 'undefined' && document.documentElement && document.documentElement.classList.contains('reduced-motion'));
 found.scrollIntoView({behavior: reduceMotion || opts.instant ? 'auto' : 'smooth', block:'center'});
 found.classList.remove('kt-flash');
 void found.offsetWidth;
 found.classList.add('kt-flash');
 return true;
}
$('ktmReplyCancel').addEventListener('click',() => { clearKtmReply(); $('ktmInput').focus(); });
let mentionState = {open:false,start:0,end:0,items:[],index:0};
function assessLinkSafetyLocal(rawUrl, label = '') {
 const input = String(rawUrl ?? '').trim();
 const labelText = String(label ?? '').trim();
 const reasons = [];
 const addReason = (severity, code, ko, en) => { if (!reasons.some(r => r.code === code)) reasons.push({severity, code, ko, en}); };
 let parsed = null;
 try { parsed = new URL(input); } catch { parsed = null; }
 const protocol = parsed ? parsed.protocol.toLowerCase() : '';
 const host = parsed ? parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '') : '';
 const hostNoWww = host.replace(/^www\./, '');
 const ipv4Parts = (() => {
  if (!/^\d{1,3}(?:\.\d{1,3}){3}$/.test(host)) return null;
  const parts = host.split('.').map(part => Number(part));
  return parts.every(part => part >= 0 && part <= 255) ? parts : null;
 })();
 const isIpv4 = !!ipv4Parts;
 const isIpv6 = host.includes(':');
 const isPrivateIpv4 = !!(ipv4Parts && (
  ipv4Parts[0] === 0 || ipv4Parts[0] === 10 || ipv4Parts[0] === 127 ||
  (ipv4Parts[0] === 100 && ipv4Parts[1] >= 64 && ipv4Parts[1] <= 127) ||
  (ipv4Parts[0] === 169 && ipv4Parts[1] === 254) ||
  (ipv4Parts[0] === 172 && ipv4Parts[1] >= 16 && ipv4Parts[1] <= 31) ||
  (ipv4Parts[0] === 192 && ipv4Parts[1] === 168)
 ));
 const isLocalhost = host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal');
 const isPrivateIpv6 = host === '::1' || host === '::' || host === '0:0:0:0:0:0:0:1' || (isIpv6 && (/^f[cd]/i.test(host) || /^fe[89ab]/i.test(host) || /^ff/i.test(host))) || (host.startsWith('::ffff:') && /^(::ffff:)(0\.|10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.)/.test(host));
 if (!parsed || (protocol !== 'http:' && protocol !== 'https:')) {
  addReason('danger','unsafe_scheme','http 또는 https 주소가 아닙니다. 실행형 주소일 수 있어 열지 않습니다.','This is not an http or https URL. It may be an executable scheme and will not be opened.');
 } else {
  if (parsed.username || parsed.password) addReason('danger','embedded_credentials','주소에 사용자 정보가 포함되어 있습니다. 로그인 정보를 가장한 주소일 수 있습니다.','The URL contains embedded user information, which is often used to disguise the real destination.');
  if (isLocalhost || isPrivateIpv4 || isPrivateIpv6) addReason('danger','private_host','내부망 또는 이 기기만 가리키는 주소입니다. 외부 메시지의 링크로는 위험할 수 있습니다.','This points at localhost or a private network address, which is risky in an external message.');
  if (host.includes('xn--')) addReason('caution','punycode_domain','유사 문자 도메인(퓨니코드) 가능성이 있습니다. 표시된 글자와 실제 도메인을 비교해 보세요.','This domain uses punycode and may imitate another name. Compare the visible label with the real domain.');
  const benignExts = new Set(['md','pdf','txt','py','ts','tsx','js','jsx','json','dart','png','jpg','jpeg','gif','webp','svg','zip','tar','gz','csv','xlsx','docx','pptx','html','htm','xml','yaml','yml','toml','log','mp4','mp3','wav','apk','exe','dmg','pkg','sh','bat','cmd','ps1','msi','scr','vbs','jar']);
  const extractLabelHost = value => {
   const raw = String(value ?? '').trim();
   if (!raw) return '';
   if (/^https?:\/\//i.test(raw)) {
    try { return new URL(raw).hostname.toLowerCase().replace(/^\[|\]$/g, '').replace(/^www\./, ''); } catch { return ''; }
   }
   const domainMatch = /^(?:www\.)?((?:[a-z0-9-]+\.)+([a-z]{2,}))(?::\d{1,5})?(?:[/?#]\S*)?$/i.exec(raw);
   if (!domainMatch) return '';
   if (benignExts.has(domainMatch[2].toLowerCase())) return '';
   return domainMatch[1].toLowerCase().replace(/^www\./, '');
  };
  const labelHost = extractLabelHost(labelText);
  const sameFamily = labelHost && hostNoWww && (labelHost === hostNoWww || hostNoWww.endsWith('.' + labelHost) || labelHost.endsWith('.' + hostNoWww));
  if (labelHost && hostNoWww && !sameFamily) addReason('danger','label_mismatch','표시된 글자의 도메인과 실제 이동 도메인이 다릅니다.','The visible label domain does not match the actual destination domain.');
  if (protocol === 'http:') addReason('caution','insecure_http','암호화되지 않은 http 주소입니다.','This destination uses unencrypted http.');
  if (isIpv4 || isIpv6) addReason('caution','raw_ip_host','도메인 이름 대신 숫자 IP 주소를 사용합니다.','This destination uses a raw IP address instead of a domain name.');
  const shorteners = new Set(['bit.ly','tinyurl.com','t.co','goo.gl','is.gd','buff.ly','ow.ly','rb.gy','cutt.ly','shorturl.at','rebrand.ly','han.gl','me2.do','vo.la','s.id','tiny.cc','bitly.com','naver.me']);
  if (shorteners.has(hostNoWww)) addReason('caution','url_shortener','단축 주소라 실제 목적지가 숨겨져 있습니다. 연결 확장 결과를 확인하세요.','This is a URL shortener, so the real destination is hidden. Check the expanded result.');
  const pathName = parsed.pathname.toLowerCase();
  if (/\.(apk|exe|dmg|pkg|sh|bat|cmd|ps1|msi|scr|vbs|jar)$/.test(pathName)) addReason('danger','executable_download','실행 파일 또는 설치 파일로 바로 연결되는 주소입니다.','This URL links directly to an executable or installer file.');
 }
 const hasDanger = reasons.some(reason => reason.severity === 'danger');
 const hasCaution = reasons.some(reason => reason.severity === 'caution');
 return {url:input,label:labelText,verdict:hasDanger ? 'danger' : (hasCaution ? 'caution' : 'safe'),reasons,host,protocol};
}
function linkSafetyRank(verdict) {
 const key = text(verdict).toLowerCase();
 return key === 'danger' ? 2 : (key === 'caution' ? 1 : 0);
}
function normalizeLinkSafetyReason(reason) {
 if (!reason) return null;
 if (typeof reason === 'string') return {severity:'caution',code:'server:' + reason,ko:reason,en:reason};
 const code = text(reason.code || reason.reason || 'server');
 const message = text(reason.message || reason.detail || reason.ko || reason.en || code);
 const severity = text(reason.severity || reason.level || 'caution').toLowerCase();
 return {severity:severity === 'danger' ? 'danger' : (severity === 'safe' ? 'safe' : 'caution'),code,ko:text(reason.ko || message),en:text(reason.en || message)};
}
function mergeLinkSafetyAssessment(local, remote) {
 const merged = {...local,reasons:[]};
 const seenCodes = new Set();
 const addNormalized = rawReason => {
  const reason = normalizeLinkSafetyReason(rawReason);
  if (!reason) return;
  const key = text(reason.code).toLowerCase() || (reason.severity + ':' + reason.ko);
  if (seenCodes.has(key)) return;
  seenCodes.add(key);
  merged.reasons.push(reason);
  if (linkSafetyRank(reason.severity) > linkSafetyRank(merged.verdict)) merged.verdict = reason.severity;
 };
 if (remote && typeof remote === 'object') {
  const remoteVerdict = text(remote.risk || remote.verdict || remote.safety || remote.level || '').toLowerCase();
  if (linkSafetyRank(remoteVerdict) > linkSafetyRank(merged.verdict)) merged.verdict = remoteVerdict;
  for (const rawReason of (Array.isArray(remote.reasons) ? remote.reasons : [])) addNormalized(rawReason);
 }
 for (const localReason of (local && Array.isArray(local.reasons) ? local.reasons : [])) addNormalized(localReason);
 return merged;
}
let linkSafetyState = {url:'',label:'',finalUrl:'',redirectCount:0,contentType:'',assessment:null,checking:false,seq:0};
function renderLinkSafetyDialog() {
 const state = linkSafetyState;
 const assessment = state.assessment || assessLinkSafetyLocal(state.url,state.label);
 const verdict = assessment.verdict || 'safe';
 const badge = $('linkSafetyBadge');
 if (badge) {
  badge.className = 'link-safety-badge is-' + verdict;
  setKubSlotIcon(badge, verdict === 'danger' || verdict === 'caution' ? 'alert' : 'shield', 'sm');
  setKubBtnLabel(badge, verdict === 'danger' ? t('위험','Danger') : (verdict === 'caution' ? t('주의','Caution') : t('안전','Safe')));
 }
 if ($('linkSafetyHost')) $('linkSafetyHost').textContent = assessment.host || t('호스트 확인 불가','Host unavailable');
 if ($('linkSafetyUrl')) $('linkSafetyUrl').textContent = state.url;
 const finalUrl = state.finalUrl && state.finalUrl !== state.url ? state.finalUrl : '';
 const finalRow = $('linkSafetyFinalRow');
 if (finalRow) finalRow.hidden = !finalUrl;
 if ($('linkSafetyFinalUrl')) $('linkSafetyFinalUrl').textContent = finalUrl;
 const meta = [];
 if (state.redirectCount > 0) meta.push(t('리다이렉트 ' + state.redirectCount + '회',state.redirectCount + ' redirect(s)'));
 if (state.contentType) meta.push(t('콘텐츠 형식: ' + state.contentType,'Content type: ' + state.contentType));
 if ($('linkSafetyProbeMeta')) { $('linkSafetyProbeMeta').textContent = meta.join(' · '); $('linkSafetyProbeMeta').hidden = !meta.length; }
 if ($('linkSafetyChecking')) { $('linkSafetyChecking').hidden = !state.checking; setKubBtnLabel('linkSafetyChecking', t('실제 연결 결과를 확인하는 중…','Checking the live destination…')); }
 const list = $('linkSafetyReasons');
 if (list) {
  list.replaceChildren();
  const reasons = Array.isArray(assessment.reasons) ? assessment.reasons : [];
  if (!reasons.length) {
   list.append(el('li','',t('즉시 확인되는 위험 신호가 없습니다. 그래도 열기 전에 주소를 한 번 더 확인하세요.','No immediate warning signs were detected. Still verify the address before opening it.')));
  } else {
   for (const reason of reasons) {
    const prefix = reason.severity === 'danger' ? '🔴 ' : (reason.severity === 'caution' ? '🟡 ' : '🟢 ');
    list.append(el('li','',prefix + t(reason.ko,reason.en)));
   }
  }
 }
 const openBtn = $('linkSafetyOpenBtn');
 if (openBtn) {
  const target = state.finalUrl || state.url;
  const targetAssessment = assessLinkSafetyLocal(target,'');
  openBtn.classList.toggle('link-open-danger',verdict === 'danger');
  openBtn.disabled = targetAssessment.protocol !== 'http:' && targetAssessment.protocol !== 'https:';
 }
}
function renderLinkSafetyIfOpen() {
 const dlg = $('linkSafetyDialog');
 if (dlg && dlg.open) renderLinkSafetyDialog();
}
function openLinkWithSafetyCheck(url, label = '') {
 url = text(url).trim();
 label = text(label).trim();
 if (!url) return;
 const localAssessment = assessLinkSafetyLocal(url, label);
 linkSafetyState = {
  url,
  label,
  finalUrl:'',
  redirectCount:0,
  contentType:'',
  assessment:localAssessment,
  checking:true,
  seq:(linkSafetyState.seq || 0) + 1,
 };
 renderLinkSafetyDialog();
 const dlg = $('linkSafetyDialog');
 if (dlg && !dlg.open) dlg.showModal();
 const seq = linkSafetyState.seq;
 api('/api/link-safety?url=' + encodeURIComponent(url) + (label ? '&label=' + encodeURIComponent(label) : '')).then(remote => {
  if (linkSafetyState.seq !== seq) return;
  linkSafetyState.assessment = mergeLinkSafetyAssessment(localAssessment, remote);
  linkSafetyState.finalUrl = text(remote && (remote.final_url || remote.finalUrl) || '');
  linkSafetyState.redirectCount = Number(remote && (remote.redirect_count ?? remote.redirectCount) || 0) || 0;
  linkSafetyState.contentType = text(remote && (remote.content_type || remote.contentType) || '');
  linkSafetyState.checking = false;
  renderLinkSafetyDialog();
 }).catch(() => {
  if (linkSafetyState.seq !== seq) return;
  linkSafetyState.checking = false;
  renderLinkSafetyDialog();
 });
}
if ($('linkSafetyOpenBtn')) $('linkSafetyOpenBtn').addEventListener('click',() => {
 const target = linkSafetyState.finalUrl || linkSafetyState.url;
 const targetAssessment = assessLinkSafetyLocal(target,'');
 if (targetAssessment.protocol !== 'http:' && targetAssessment.protocol !== 'https:') return;
 window.open(target, '_blank', 'noopener,noreferrer');
 $('linkSafetyDialog')?.close();
});
if ($('linkSafetyCopyBtn')) $('linkSafetyCopyBtn').addEventListener('click',() => copyPlainText(linkSafetyState.finalUrl || linkSafetyState.url, $('linkSafetyCopyBtn')));
if ($('linkSafetyCancelBtn')) $('linkSafetyCancelBtn').addEventListener('click',() => $('linkSafetyDialog')?.close());
if ($('linkSafetyCloseX')) $('linkSafetyCloseX').addEventListener('click',() => $('linkSafetyDialog')?.close());
if ($('linkSafetyDialog')) $('linkSafetyDialog').addEventListener('click',event => { if (event.target === $('linkSafetyDialog')) $('linkSafetyDialog').close(); });
function appendInlineRich(container, rawStr) {
 const str = text(rawStr);
 const re = /(`[^`\n]+`)|(\*\*[^*\n]+?\*\*)|(\[([^\]\n]{1,200})\]\((file:\/\/[^\s<>)`]+)\))|(\[([^\]\n]{1,200})\]\((https?:\/\/[^\s<>)"]+)\))|(https?:\/\/[^\s<>"]+)|((?:^|\s)@[^\s@]+)/g;
 let last = 0, m;
 while ((m = re.exec(str)) !== null) {
  if (m[1]) {
   if (m.index > last) container.append(document.createTextNode(str.slice(last, m.index)));
   container.append(el('code','kt-inline-code',m[1].slice(1,-1)));
   last = m.index + m[1].length;
  } else if (m[2]) {
   if (m.index > last) container.append(document.createTextNode(str.slice(last, m.index)));
   const strong = el('strong');
   appendInlineRich(strong, m[2].slice(2,-2));
   container.append(strong);
   last = m.index + m[2].length;
  } else if (m[3]) {
   // Local file reference: clean chip with the label only — never a clickable file:// link, never the raw path.
   if (m.index > last) container.append(document.createTextNode(str.slice(last, m.index)));
   const rawLabel = text(m[4]).trim();
   const baseName = text(m[5]).trim().split('/').filter(Boolean).pop() || '';
   const label = rawLabel || baseName || t('첨부 파일','file');
   container.append(el('span','kt-file-ref',label));
   last = m.index + m[3].length;
  } else if (m[6]) {
   const label = text(m[7]).trim();
   let url = text(m[8]).trim();
   if (m.index > last) container.append(document.createTextNode(str.slice(last, m.index)));
   const a = document.createElement('a');
   a.className = 'kt-link'; a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = label || url;
   a.addEventListener('click',event => { event.preventDefault(); event.stopPropagation(); openLinkWithSafetyCheck(url, label); });
   container.append(a);
   last = m.index + m[6].length;
  } else if (m[9]) {
   let url = m[9], trail = '';
   while (url.length > 8 && /[.,!?;:)\]}'"]$/.test(url)) { trail = url.slice(-1) + trail; url = url.slice(0,-1); }
   if (m.index > last) container.append(document.createTextNode(str.slice(last, m.index)));
   const a = document.createElement('a');
   a.className = 'kt-link'; a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = url;
   a.addEventListener('click',event => { event.preventDefault(); event.stopPropagation(); openLinkWithSafetyCheck(url, url); });
   container.append(a);
   if (trail) container.append(document.createTextNode(trail));
   last = m.index + m[9].length;
  } else if (m[10]) {
   const full = m[10], lead = /^\s/.test(full) ? full[0] : '', token = lead ? full.slice(1) : full;
   const idx = m.index + lead.length;
   if (idx > last) container.append(document.createTextNode(str.slice(last, idx)));
   container.append(el('span','kt-mention',token));
   last = idx + token.length;
  }
 }
 if (last < str.length) container.append(document.createTextNode(str.slice(last)));
}
const MD_HEADING_RE = /^(#{1,4})\s+(.+)$/;
function renderRichTextNodes(rawContent) {
 const src = text(rawContent);
 const nodes = [];
 let buf = [];
 const flushText = () => {
  if (!buf.length) return;
  const joined = buf.join('\n').replace(/^\n+|\n+$/g,'');
  buf = [];
  if (!joined) return;
  const p = el('p','kt-text');
  appendInlineRich(p, joined);
  nodes.push(p);
 };
 for (const line of src.split(/\r?\n/)) {
  const hm = MD_HEADING_RE.exec(text(line).trim());
  if (hm) {
   flushText();
   const heading = el('div', 'kt-md-heading kt-md-h' + hm[1].length);
   appendInlineRich(heading, hm[2]);
   nodes.push(heading);
   continue;
  }
  buf.push(line);
 }
 flushText();
 return nodes;
}
function splitMdTableRow(line) {
 const trimmed = text(line).trim();
 if (!trimmed || !trimmed.includes('|')) return null;
 let body = trimmed;
 if (body.startsWith('|')) body = body.slice(1);
 if (body.endsWith('|') && !body.endsWith('\\|')) body = body.slice(0,-1);
 const cells = [];
 let cur = '';
 for (let i = 0; i < body.length; i++) {
  if (body[i] === '\\' && body[i + 1] === '|') { cur += '|'; i++; }
  else if (body[i] === '|') { cells.push(cur.trim()); cur = ''; }
  else cur += body[i];
 }
 cells.push(cur.trim());
 return cells;
}
function parseMdTableAlign(line) {
 const cells = splitMdTableRow(line);
 if (!cells || cells.length < 2) return null;
 const aligns = [];
 for (const cell of cells) {
  const clean = cell.replace(/\s+/g,'');
  if (!/^:?-{2,}:?$/.test(clean)) return null;
  if (clean.startsWith(':') && clean.endsWith(':')) aligns.push('center');
  else if (clean.endsWith(':')) aligns.push('right');
  else aligns.push('left');
 }
 return aligns;
}
const SVG_BLOCKED_TAGS = new Set(['script','foreignobject','iframe','object','embed','audio','video','link','meta','base','applet']);
function sanitizeSvgToDataUrl(rawSvg) {
 const src = text(rawSvg).trim();
 if (!src || src.length > 250000 || !/^<svg[\s>]/i.test(src)) return null;
 let doc;
 try { doc = new DOMParser().parseFromString(src, 'image/svg+xml'); } catch { return null; }
 if (!doc || doc.querySelector('parsererror')) {
  const repaired = src.replace(/&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#x[0-9a-fA-F]+);)/g, '&amp;');
  if (repaired === src) return null;
  try { doc = new DOMParser().parseFromString(repaired, 'image/svg+xml'); } catch { return null; }
  if (!doc || doc.querySelector('parsererror')) return null;
 }
 const root = doc.documentElement;
 if (!root || root.tagName.toLowerCase() !== 'svg') return null;
 if (!root.getAttribute('xmlns')) root.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
 const toRemove = [];
 const walk = node => {
  if (node.nodeType !== 1) return;
  const tag = node.tagName.toLowerCase().replace(/^.*:/,'');
  if (SVG_BLOCKED_TAGS.has(tag)) { toRemove.push(node); return; }
  for (const attr of [...node.attributes]) {
   const name = attr.name.toLowerCase(), val = text(attr.value).trim();
   if (name.startsWith('on') || name === 'srcdoc') { node.removeAttribute(attr.name); continue; }
   if (name === 'href' || name === 'xlink:href' || name === 'src') {
    if (!val.startsWith('#')) { node.removeAttribute(attr.name); continue; }
   }
   if (/javascript:|vbscript:|data\s*:\s*text\/html/i.test(val)) { node.removeAttribute(attr.name); continue; }
  }
  for (const child of node.children) walk(child);
 };
 walk(root);
 for (const bad of toRemove) bad.remove();
 const serialized = new XMLSerializer().serializeToString(root);
 return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(serialized);
}
const mermaidRenderCache = new Map();
let mermaidLoadPromise = null, mermaidUidSeq = 0;
function ensureMermaidLib() {
 if (window.mermaid && typeof window.mermaid.render === 'function') return Promise.resolve(window.mermaid);
 if (mermaidLoadPromise) return mermaidLoadPromise;
 mermaidLoadPromise = new Promise((resolve, reject) => {
  const s = document.createElement('script');
  s.src = 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js';
  s.async = true;
  const timer = setTimeout(() => { mermaidLoadPromise = null; reject(new Error('Mermaid load timeout')); }, 10000);
  s.onload = () => {
   clearTimeout(timer);
   if (window.mermaid && typeof window.mermaid.render === 'function') resolve(window.mermaid);
   else { mermaidLoadPromise = null; reject(new Error('Mermaid unavailable')); }
  };
  s.onerror = () => { clearTimeout(timer); mermaidLoadPromise = null; reject(new Error('Mermaid CDN failed')); };
  document.head.append(s);
 });
 return mermaidLoadPromise;
}
function renderDiagramCard(kind, source) {
 const card = el('div','kt-diagram-card');
 const head = el('div','kt-diagram-head');
 const tagLabel = kind === 'mermaid' ? 'Mermaid' : 'SVG';
 head.append(el('span','kt-diagram-tag',tagLabel));
 const acts = el('div','kt-diagram-acts');
 const zoomBtn = el('button','kt-diagram-btn',t('🔍 확대','🔍 Expand'));
 zoomBtn.type = 'button'; zoomBtn.hidden = true;
 const inspectBtn = el('button','kt-diagram-btn kt-code-expand',t('⤢ 아티팩트','⤢ Inspect'));
 inspectBtn.type = 'button';
 inspectBtn.dataset.codeExpand = kind;
 const inspectLbl = t(tagLabel + ' 아티팩트 크게 보기', 'Inspect ' + tagLabel + ' artifact');
 inspectBtn.setAttribute('aria-label', inspectLbl);
 inspectBtn.title = inspectLbl;
 const codeBtn = el('button','kt-diagram-btn',t('코드','Code'));
 codeBtn.type = 'button';
 acts.append(zoomBtn, inspectBtn, codeBtn);
 head.append(acts);
 const stage = el('div','kt-diagram-stage');
 const pre = el('pre','kt-code-block');
 pre.append(el('code','',source));
 pre.hidden = true;
 let showingCode = false, renderedUrl = '';
 inspectBtn.addEventListener('click', event => {
  event.stopPropagation();
  if (typeof openCodeArtifactDialog === 'function') {
   openCodeArtifactDialog({ kind, lang: kind, source, svgDataUrl: renderedUrl, triggerEl: inspectBtn });
  }
 });
 const filename = kind === 'mermaid' ? 'diagram.svg' : 'graphic.svg';
 const mountImage = dataUrl => {
  renderedUrl = dataUrl;
  stage.replaceChildren();
  const img = document.createElement('img');
  img.className = 'kt-diagram-img';
  img.alt = tagLabel + ' diagram';
  img.src = dataUrl;
  img.title = t('클릭하여 크게 보기','Click to expand');
  img.addEventListener('click',event => { event.stopPropagation(); openImageLightbox(dataUrl, filename, dataUrl); });
  stage.append(img);
  zoomBtn.hidden = false;
 };
 zoomBtn.addEventListener('click',event => {
  event.stopPropagation();
  if (renderedUrl) openImageLightbox(renderedUrl, filename, renderedUrl);
 });
 codeBtn.addEventListener('click',event => {
  event.stopPropagation();
  showingCode = !showingCode;
  stage.hidden = showingCode;
  pre.hidden = !showingCode;
  codeBtn.textContent = showingCode ? t('보기','View') : t('코드','Code');
 });
 card.append(head, stage, pre);
 if (kind === 'svg') {
  const dataUrl = sanitizeSvgToDataUrl(source);
  if (dataUrl) {
   mountImage(dataUrl);
  } else {
   stage.hidden = true; pre.hidden = false; showingCode = true;
   codeBtn.hidden = true;
  }
  return card;
 }
 // Mermaid diagram (cached per theme + source to avoid flicker across refreshes)
 const cacheKey = (theme === 'light' ? 'light' : 'dark') + ':' + source;
 const cached = mermaidRenderCache.get(cacheKey);
 if (cached && cached.dataUrl) {
  mountImage(cached.dataUrl);
  return card;
 }
 if (cached && cached.error) {
  stage.replaceChildren(el('div','kt-diagram-status',t('Mermaid 렌더 실패 — 원본 코드 표시','Mermaid render failed — showing source')));
  pre.hidden = false; showingCode = true; codeBtn.textContent = t('보기','View');
  return card;
 }
 stage.append(el('div','kt-diagram-status',t('Mermaid 다이어그램 렌더링 중…','Rendering Mermaid diagram…')));
 ensureMermaidLib().then(async m => {
  m.initialize({
   startOnLoad: false,
   securityLevel: 'strict',
   theme: theme === 'light' ? 'default' : 'dark',
   htmlLabels: false,
   flowchart: { htmlLabels: false, useMaxWidth: true },
   fontFamily: '-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif',
  });
  const uid = 'pb_mmd_' + (++mermaidUidSeq) + '_' + Date.now().toString(36);
  const res = await m.render(uid, source);
  const cleanUrl = sanitizeSvgToDataUrl(res && res.svg ? res.svg : '');
  if (!cleanUrl) throw new Error('Invalid rendered SVG');
  if (mermaidRenderCache.size > 60) mermaidRenderCache.clear();
  mermaidRenderCache.set(cacheKey, {dataUrl: cleanUrl});
  if (card.isConnected) mountImage(cleanUrl);
 }).catch(err => {
  mermaidRenderCache.set(cacheKey, {error: text(err && err.message || 'error')});
  if (card.isConnected) {
   stage.replaceChildren(el('div','kt-diagram-status',t('Mermaid 렌더 실패 — 원본 코드 표시','Mermaid render failed — showing source')));
   pre.hidden = false; showingCode = true; codeBtn.textContent = t('보기','View');
  }
 });
 return card;
}
// --- Chat visual card: sanitized SVG · chart · Mermaid renderer (start) ---
const CHAT_VISUAL_SVG_NS = 'http://www.w3.org/2000/svg';
const CHAT_VISUAL_TAG_ALLOW = new Set(['svg','g','path','rect','circle','ellipse','line','polyline','polygon','text','tspan','defs','lineargradient','radialgradient','stop','marker','clippath','title','desc']);
const CHAT_VISUAL_TAG_CANON = { lineargradient:'linearGradient', radialgradient:'radialGradient', clippath:'clipPath' };
const CHAT_VISUAL_DROP_TAGS = new Set(['script','foreignobject','iframe','object','embed','style','a','image','use','animate','set','feimage','audio','video','link','meta','base','applet']);
const CHAT_VISUAL_ATTR_ALLOW = new Set(['viewbox','width','height','d','x','y','x1','y1','x2','y2','cx','cy','r','rx','ry','points','fill','stroke','stroke-width','stroke-dasharray','stroke-linecap','stroke-linejoin','opacity','fill-opacity','stroke-opacity','transform','font-size','font-weight','font-family','text-anchor','dominant-baseline','dx','dy','offset','stop-color','stop-opacity','id','marker-end','marker-start','markerwidth','markerheight','refx','refy','orient','clip-path','preserveaspectratio','class']);
const CHAT_VISUAL_ATTR_CANON = { viewbox:'viewBox', markerwidth:'markerWidth', markerheight:'markerHeight', refx:'refX', refy:'refY', preserveaspectratio:'preserveAspectRatio' };
const CHAT_VISUAL_URL_ATTRS = { fill:1, stroke:1, 'clip-path':1, 'marker-end':1, 'marker-start':1 };
const CHAT_VISUAL_BAD_VALUE_RE = /javascript\s*:|vbscript\s*:|data\s*:|https?\s*:|expression\s*\(/i;
function cvCopySanitizedAttrs(srcNode, dstNode) {
 const attrs = Array.prototype.slice.call(srcNode.attributes || []);
 for (const attr of attrs) {
  const name = String(attr.name || '').toLowerCase();
  if (!CHAT_VISUAL_ATTR_ALLOW.has(name)) continue;
  if (name.startsWith('on')) continue;
  const value = text(attr.value == null ? '' : attr.value);
  if (CHAT_VISUAL_BAD_VALUE_RE.test(value)) continue;
  if (/^\s*url\s*\(/i.test(value)) {
   if (!CHAT_VISUAL_URL_ATTRS[name]) continue;
   if (!/^url\(#[A-Za-z0-9_-]+\)$/.test(value.trim())) continue;
  }
  const canonical = CHAT_VISUAL_ATTR_CANON[name] || name;
  dstNode.setAttribute(canonical, value);
 }
}
function cvRebuildSanitizedChildren(srcNode, dstNode) {
 const children = Array.prototype.slice.call(srcNode.childNodes || []);
 for (const child of children) {
  if (child.nodeType === 3) {
   const value = text(child.nodeValue == null ? (child.textContent || '') : child.nodeValue);
   if (value.trim()) dstNode.append(document.createTextNode(value));
   continue;
  }
  if (child.nodeType !== 1) continue;
  const tag = String(child.tagName || '').toLowerCase().replace(/^.*:/, '');
  if (CHAT_VISUAL_DROP_TAGS.has(tag)) continue;
  if (!CHAT_VISUAL_TAG_ALLOW.has(tag)) continue;
  const next = document.createElementNS(CHAT_VISUAL_SVG_NS, CHAT_VISUAL_TAG_CANON[tag] || tag);
  cvCopySanitizedAttrs(child, next);
  cvRebuildSanitizedChildren(child, next);
  dstNode.append(next);
 }
}
function cvEscapeStrayXmlAmpersands(rawSvg) {
 return text(rawSvg).replace(/&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#x[0-9a-fA-F]+);)/g, '&amp;');
}
function renderSanitizedSvgElement(rawSvg) {
 const src = text(rawSvg).trim();
 if (!src || src.length > 250000) return null;
 const parseSvgDoc = input => {
  let doc = null;
  try { doc = new DOMParser().parseFromString(input, 'image/svg+xml'); } catch { return null; }
  if (!doc || !doc.documentElement) return null;
  try {
   if (typeof doc.querySelector === 'function' && doc.querySelector('parsererror')) return null;
  } catch {}
  return doc;
 };
 let doc = parseSvgDoc(src);
 if (!doc) {
  const repaired = cvEscapeStrayXmlAmpersands(src);
  if (repaired !== src) doc = parseSvgDoc(repaired);
 }
 if (!doc || !doc.documentElement) return null;
 const root = doc.documentElement;
 if (String(root.tagName || '').toLowerCase().replace(/^.*:/, '') !== 'svg') return null;
 const out = document.createElementNS(CHAT_VISUAL_SVG_NS, 'svg');
 cvCopySanitizedAttrs(root, out);
 cvRebuildSanitizedChildren(root, out);
 if (!out.getAttribute('viewBox')) {
  const w = parseFloat(out.getAttribute('width')) || 640;
  const h = parseFloat(out.getAttribute('height')) || 360;
  out.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
 }
 if (!out.getAttribute('preserveAspectRatio')) out.setAttribute('preserveAspectRatio', 'xMidYMid meet');
 out.setAttribute('style', 'width:100%;max-width:100%;height:auto;display:block');
 return out;
}
function cvSvg(tag, attrs, content) {
 const node = document.createElementNS(CHAT_VISUAL_SVG_NS, tag);
 if (attrs) {
  for (const key of Object.keys(attrs)) {
   if (attrs[key] != null) node.setAttribute(key, String(attrs[key]));
  }
 }
 if (content != null) node.textContent = text(content);
 return node;
}
function cvText(parent, x, y, str, attrs) {
 const node = cvSvg('text', Object.assign({ x, y }, attrs || {}), str);
 parent.append(node);
 return node;
}
function cvTextWidth(str, fontSize) {
 let units = 0;
 for (const ch of text(str)) {
  units += /[\u1100-\u115F\u2E80-\uA4CF\uAC00-\uD7A3\uF900-\uFAFF\uFE30-\uFE4F\uFF00-\uFF60]/.test(ch) ? 1.9 : 1;
 }
 return Math.ceil(units * fontSize * 0.62) + 6;
}
function cvClipText(str, maxWidth, fontSize) {
 let out = text(str);
 while (out.length > 1 && cvTextWidth(out, fontSize) > maxWidth) out = out.slice(0, -1);
 return out === text(str) ? out : out + '…';
}
function cvFmtNum(value) {
 const n = Number(value);
 if (!Number.isFinite(n)) return '0';
 const rounded = Math.round(Math.abs(n) * 100) / 100;
 return (n < 0 ? '-' : '') + String(rounded);
}
function cvNiceMax(value) {
 const v = Number(value);
 if (!Number.isFinite(v) || v <= 0) return 1;
 const mag = Math.pow(10, Math.floor(Math.log10(v)));
 for (const step of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) {
  if (step * mag >= v) return step * mag;
 }
 return 10 * mag;
}
const CHAT_VISUAL_PALETTE = { blue:'var(--accent)', cyan:'var(--accent)', green:'var(--teal)', teal:'var(--teal)', amber:'var(--amber)', yellow:'var(--amber)', red:'var(--rose)', rose:'var(--rose)', purple:'var(--openbot-text)', violet:'var(--openbot-text)', gray:'var(--muted)', grey:'var(--muted)', slate:'var(--muted)' };
function chatVisualColor(color, fallback) {
 const c = text(color).trim().toLowerCase();
 if (CHAT_VISUAL_PALETTE[c]) return CHAT_VISUAL_PALETTE[c];
 if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(c)) return c;
 return fallback || 'var(--accent)';
}
const CHART_VISUAL_WIDTH = 640;
// Chart blocks are written by an LLM, which sometimes emits JS-object style
// pseudo-JSON (`JSON({type:"bar", items:[{label:'a', value:1},]})`). Accept
// that shape so the chart renders instead of showing raw source: strip an
// outer `JSON( ... )` wrapper, quote bare keys, turn single-quoted strings
// into JSON strings and drop trailing commas. Strings are copied verbatim.
function chatVisualRelaxedJson(source) {
 let src = text(source).trim();
 try { return JSON.parse(src); } catch {}
 const wrap = /^JSON\s*\(([\s\S]*)\)\s*;?$/i.exec(src);
 if (wrap) src = wrap[1].trim();
 let out = '';
 let i = 0;
 const n = src.length;
 while (i < n) {
  const ch = src[i];
  if (ch === '"' || ch === "'") {
   const quote = ch;
   let body = '';
   i += 1;
   while (i < n && src[i] !== quote) {
    if (src[i] === '\\' && i + 1 < n) {
     const next = src[i + 1];
     if (next === "'" && quote === "'") body += "'";
     else body += '\\' + next;
     i += 2;
     continue;
    }
    if (src[i] === '"' && quote === "'") body += '\\"';
    else body += src[i];
    i += 1;
   }
   if (i >= n) return null;
   out += '"' + body + '"';
   i += 1;
   continue;
  }
  if (/[A-Za-z_$]/.test(ch)) {
   let j = i;
   while (j < n && /[\w$-]/.test(src[j])) j += 1;
   const word = src.slice(i, j);
   let k = j;
   while (k < n && /\s/.test(src[k])) k += 1;
   if (src[k] === ':' && !['true', 'false', 'null'].includes(word)) out += '"' + word + '"';
   else out += word;
   i = j;
   continue;
  }
  if (ch === ',') {
   let k = i + 1;
   while (k < n && /\s/.test(src[k])) k += 1;
   if (src[k] === '}' || src[k] === ']') { i += 1; continue; }
  }
  out += ch;
  i += 1;
 }
 try { return JSON.parse(out); } catch { return null; }
}
function chatVisualChartSpec(source) {
 const raw = chatVisualRelaxedJson(source);
 if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
 const type = String(raw.type || 'bar').trim().toLowerCase();
 const items = [];
 if (Array.isArray(raw.items)) {
  for (const it of raw.items) {
   if (it && typeof it === 'object' && !Array.isArray(it)) {
    const value = Number(it.value);
    const max = it.max == null ? null : Number(it.max);
    items.push({ label: text(it.label), value: Number.isFinite(value) ? value : 0, max: Number.isFinite(max) ? max : null, color: text(it.color || ''), note: text(it.note || '') });
   }
  }
 } else if (Array.isArray(raw.labels) && Array.isArray(raw.values)) {
  raw.labels.forEach((label, idx) => {
   const value = Number(raw.values[idx]);
   const max = Array.isArray(raw.maxes) ? Number(raw.maxes[idx]) : (raw.max == null ? null : Number(raw.max));
   items.push({ label: text(label), value: Number.isFinite(value) ? value : 0, max: Number.isFinite(max) ? max : null, color: text(Array.isArray(raw.colors) ? (raw.colors[idx] || '') : ''), note: '' });
  });
 } else if (Array.isArray(raw.series) && raw.series.length && Array.isArray(raw.series[0].data) && Array.isArray(raw.labels)) {
  raw.labels.forEach((label, idx) => {
   const value = Number(raw.series[0].data[idx]);
   items.push({ label: text(label), value: Number.isFinite(value) ? value : 0, max: null, color: text(raw.series[0].color || ''), note: '' });
  });
 }
 if (!items.length) return null;
 if (!['bar','horizontal_bar','horizontal','line','area','donut','pie','progress'].includes(type)) return null;
 return { type, title: text(raw.title || ''), subtitle: text(raw.subtitle || ''), unit: text(raw.unit || ''), items };
}
function cvChartHeaderTop(spec) {
 if (spec.title && spec.subtitle) return 46;
 if (spec.title) return 34;
 return 14;
}
function cvDrawChartHeader(spec, root) {
 if (spec.title) cvText(root, 16, 18, spec.title, { 'font-size': 13, 'font-weight': 700, fill: 'var(--text)' });
 if (spec.subtitle) cvText(root, 16, 34, spec.subtitle, { 'font-size': 11, fill: 'var(--muted)' });
}
function cvSvgRoot(width, height) {
 const root = cvSvg('svg', { viewBox: '0 0 ' + width + ' ' + height, preserveAspectRatio: 'xMidYMid meet', 'font-family': 'inherit' });
 root.setAttribute('style', 'width:100%;max-width:100%;height:auto;display:block');
 return root;
}
function cvRenderBarChart(spec) {
 const items = spec.items;
 const n = Math.max(items.length, 1);
 const maxVal = cvNiceMax(Math.max.apply(null, items.map(it => Math.max(it.value, 0)).concat([0.0001])));
 const padL = 56, padR = 14;
 const padT = cvChartHeaderTop(spec);
 const rowH = 32;
 const plotH = n * rowH + 6;
 const H = padT + plotH + 34;
 const plotW = CHART_VISUAL_WIDTH - padL - padR;
 const root = cvSvgRoot(CHART_VISUAL_WIDTH, H);
 cvDrawChartHeader(spec, root);
 const baseY = padT + plotH;
 for (let g = 0; g <= 4; g++) {
  const gy = baseY - plotH * g / 4;
  root.append(cvSvg('line', { x1: padL, x2: CHART_VISUAL_WIDTH - padR, y1: gy, y2: gy, stroke: 'var(--border)', 'stroke-width': g === 0 ? 1.2 : 0.7, 'stroke-dasharray': g === 0 ? '' : '3 4' }));
  cvText(root, padL - 6, gy + 3.5, cvFmtNum(maxVal * g / 4), { 'font-size': 10, 'text-anchor': 'end', fill: 'var(--muted)', class: 'cv-num' });
 }
 const slot = plotW / n;
 const barW = Math.min(34, slot * 0.55);
 items.forEach((it, idx) => {
  const x = padL + slot * idx + (slot - barW) / 2;
  const barH = Math.max(2, Math.max(it.value, 0) / maxVal * plotH);
  const y = baseY - barH;
  root.append(cvSvg('rect', { x, y, width: barW, height: barH, rx: 3, fill: chatVisualColor(it.color) }));
  cvText(root, x + barW / 2, y - 5, cvFmtNum(it.value) + (spec.unit ? ' ' + spec.unit : ''), { 'font-size': 10.5, 'font-weight': 600, 'text-anchor': 'middle', fill: 'var(--text)', class: 'cv-num' });
  const label = it.label || '';
  const anchorX = x + barW / 2;
  if (cvTextWidth(label, 10.5) > slot - 4) {
   const node = cvText(root, anchorX, baseY + 14, label, { 'font-size': 10.5, 'text-anchor': 'end', fill: 'var(--soft)' });
   node.setAttribute('transform', 'rotate(-30 ' + anchorX + ' ' + (baseY + 14) + ')');
  } else {
   cvText(root, anchorX, baseY + 15, label, { 'font-size': 10.5, 'text-anchor': 'middle', fill: 'var(--soft)' });
  }
 });
 return root;
}
function cvRenderHorizontalBarChart(spec) {
 const items = spec.items;
 const n = items.length;
 const maxVal = cvNiceMax(Math.max.apply(null, items.map(it => Math.max(it.value, 0)).concat([0.0001])));
 const padL = 14, labelW = 148, valW = 86, padR = 12;
 const barX = padL + labelW + 8;
 const barEnd = CHART_VISUAL_WIDTH - valW - padR;
 const trackW = Math.max(40, barEnd - barX);
 const rowH = 26;
 const padT = cvChartHeaderTop(spec);
 const H = padT + n * rowH + 12;
 const root = cvSvgRoot(CHART_VISUAL_WIDTH, H);
 cvDrawChartHeader(spec, root);
 items.forEach((it, idx) => {
  const y = padT + idx * rowH;
  const label = cvClipText(it.label || '', labelW, 11);
  cvText(root, padL + labelW, y + 11, label, { 'font-size': 11, 'text-anchor': 'end', fill: 'var(--text)' });
  root.append(cvSvg('rect', { x: barX, y: y + 2, width: trackW, height: 14, rx: 7, fill: 'var(--border)', opacity: 0.55 }));
  const fillW = Math.max(3, Math.max(it.value, 0) / maxVal * trackW);
  root.append(cvSvg('rect', { x: barX, y: y + 2, width: fillW, height: 14, rx: 7, fill: chatVisualColor(it.color) }));
  cvText(root, barEnd + 8, y + 13, cvFmtNum(it.value) + (spec.unit ? ' ' + spec.unit : ''), { 'font-size': 10.5, 'text-anchor': 'start', fill: 'var(--text)', class: 'cv-num' });
 });
 return root;
}
function cvRenderLineChart(spec) {
 const items = spec.items;
 const n = items.length;
 if (n < 1) return null;
 const maxVal = cvNiceMax(Math.max.apply(null, items.map(it => Math.max(it.value, 0)).concat([0.0001])));
 const padL = 50, padR = 14;
 const padT = cvChartHeaderTop(spec);
 const plotH = 168;
 const xLabelH = 24;
 const H = padT + plotH + xLabelH + 8;
 const plotW = CHART_VISUAL_WIDTH - padL - padR;
 const baseY = padT + plotH;
 const root = cvSvgRoot(CHART_VISUAL_WIDTH, H);
 cvDrawChartHeader(spec, root);
 for (let g = 0; g <= 4; g++) {
  const gy = baseY - plotH * g / 4;
  root.append(cvSvg('line', { x1: padL, x2: CHART_VISUAL_WIDTH - padR, y1: gy, y2: gy, stroke: 'var(--border)', 'stroke-width': g === 0 ? 1.2 : 0.7, 'stroke-dasharray': g === 0 ? '' : '3 4' }));
  cvText(root, padL - 6, gy + 3.5, cvFmtNum(maxVal * g / 4), { 'font-size': 10, 'text-anchor': 'end', fill: 'var(--muted)', class: 'cv-num' });
 }
 const xs = items.map((_, idx) => padL + (n === 1 ? plotW / 2 : plotW * idx / (n - 1)));
 const ys = items.map(it => baseY - Math.max(it.value, 0) / maxVal * plotH);
 const color = chatVisualColor(items[0].color);
 const areaPts = [padL + ',' + baseY].concat(xs.map((x, idx) => x + ',' + ys[idx])).concat([xs[n - 1] + ',' + baseY]).join(' ');
 root.append(cvSvg('polygon', { points: areaPts, fill: color, 'fill-opacity': 0.12 }));
 root.append(cvSvg('polyline', { points: xs.map((x, idx) => x + ',' + ys[idx]).join(' '), fill: 'none', stroke: color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
 items.forEach((it, idx) => {
  root.append(cvSvg('circle', { cx: xs[idx], cy: ys[idx], r: 3, fill: color, stroke: 'var(--inspector-bg)', 'stroke-width': 1.5 }));
  if (n <= 8) cvText(root, xs[idx], ys[idx] - 8, cvFmtNum(it.value) + (spec.unit ? ' ' + spec.unit : ''), { 'font-size': 10, 'text-anchor': 'middle', fill: 'var(--text)', class: 'cv-num' });
  const label = it.label || '';
  if (n > 6) {
   const node = cvText(root, xs[idx], baseY + 14, label, { 'font-size': 10, 'text-anchor': 'end', fill: 'var(--soft)' });
   node.setAttribute('transform', 'rotate(-30 ' + xs[idx] + ' ' + (baseY + 14) + ')');
  } else {
   cvText(root, xs[idx], baseY + 15, label, { 'font-size': 10.5, 'text-anchor': 'middle', fill: 'var(--soft)' });
  }
 });
 return root;
}
function cvDonutArcPath(cx, cy, r, a0, a1) {
 const x0 = (cx + r * Math.cos(a0)).toFixed(2);
 const y0 = (cy + r * Math.sin(a0)).toFixed(2);
 const x1 = (cx + r * Math.cos(a1)).toFixed(2);
 const y1 = (cy + r * Math.sin(a1)).toFixed(2);
 const large = (a1 - a0) > Math.PI ? 1 : 0;
 return 'M ' + x0 + ' ' + y0 + ' A ' + r + ' ' + r + ' 0 ' + large + ' 1 ' + x1 + ' ' + y1;
}
function cvRenderDonutChart(spec) {
 const items = spec.items.filter(it => Math.max(it.value, 0) > 0);
 if (!items.length) return null;
 const total = items.reduce((acc, it) => acc + Math.max(it.value, 0), 0) || 1;
 const cx = 118, cy = cvChartHeaderTop(spec) + 86;
 const r = 60, ringW = 20;
 const legendX = 248, legendRowH = 24;
 const legendTop = cvChartHeaderTop(spec) + 12;
 const H = Math.max(cvChartHeaderTop(spec) + 190, legendTop + items.length * legendRowH + 16);
 const root = cvSvgRoot(CHART_VISUAL_WIDTH, H);
 cvDrawChartHeader(spec, root);
 let angle = -Math.PI / 2;
 const entries = [];
 items.forEach(it => {
  const frac = Math.max(it.value, 0) / total;
  entries.push({ color: chatVisualColor(it.color), frac });
 });
 if (entries.length === 1) {
  root.append(cvSvg('circle', { cx, cy, r, fill: 'none', stroke: entries[0].color, 'stroke-width': ringW }));
 } else {
  entries.forEach(entry => {
   const a0 = angle;
   const a1 = angle + entry.frac * Math.PI * 2;
   angle = a1;
   root.append(cvSvg('path', { d: cvDonutArcPath(cx, cy, r, a0, Math.min(a1, a0 + Math.PI * 1.9999)), fill: 'none', stroke: entry.color, 'stroke-width': ringW }));
  });
 }
 cvText(root, cx, cy - 2, cvFmtNum(total) + (spec.unit ? ' ' + spec.unit : ''), { 'font-size': 16, 'font-weight': 700, 'text-anchor': 'middle', fill: 'var(--text)', class: 'cv-num' });
 cvText(root, cx, cy + 14, t('전체', 'Total'), { 'font-size': 10, 'text-anchor': 'middle', fill: 'var(--muted)' });
 entries.forEach((entry, idx) => {
  const y = legendTop + idx * legendRowH;
  root.append(cvSvg('rect', { x: legendX, y: y + 3, width: 10, height: 10, rx: 3, fill: entry.color }));
  const it = items[idx];
  const pct = Math.round(entry.frac * 1000) / 10;
  cvText(root, legendX + 18, y + 12, cvClipText(it.label || '', 300, 11), { 'font-size': 11, fill: 'var(--text)' });
  cvText(root, CHART_VISUAL_WIDTH - 14, y + 12, cvFmtNum(it.value) + (spec.unit ? ' ' + spec.unit : '') + ' · ' + pct + '%', { 'font-size': 11, 'text-anchor': 'end', fill: 'var(--soft)', class: 'cv-num' });
 });
 return root;
}
function cvRenderProgressChart(spec) {
 const items = spec.items;
 const padL = 14;
 const trackW = CHART_VISUAL_WIDTH - padL * 2;
 const rows = items.map(it => (it.note ? 56 : 42));
 const padT = cvChartHeaderTop(spec);
 const H = padT + rows.reduce((a, b) => a + b, 0) + 12;
 const root = cvSvgRoot(CHART_VISUAL_WIDTH, H);
 cvDrawChartHeader(spec, root);
 let y = padT;
 items.forEach((it, idx) => {
  const maxVal = (it.max != null && Number.isFinite(it.max) && it.max > 0) ? it.max : 100;
  const pct = Math.max(0, Math.min(100, Math.max(it.value, 0) / maxVal * 100));
  cvText(root, padL, y + 11, it.label || '', { 'font-size': 11, fill: 'var(--text)' });
  cvText(root, CHART_VISUAL_WIDTH - padL, y + 11, cvFmtNum(pct) + '%', { 'font-size': 11, 'font-weight': 700, 'text-anchor': 'end', fill: pct >= 100 ? 'var(--teal)' : 'var(--text)', class: 'cv-num' });
  const trackY = y + 16;
  root.append(cvSvg('rect', { x: padL, y: trackY, width: trackW, height: 10, rx: 5, fill: 'var(--border)', opacity: 0.55 }));
  root.append(cvSvg('rect', { x: padL, y: trackY, width: Math.max(3, trackW * pct / 100), height: 10, rx: 5, fill: chatVisualColor(it.color, pct >= 100 ? 'var(--teal)' : 'var(--accent)') }));
  if (it.note) cvText(root, padL, y + 40, cvClipText(it.note, trackW, 10), { 'font-size': 10, fill: 'var(--muted)' });
  y += rows[idx];
 });
 return root;
}
function renderChartVisualSvg(jsonSource) {
 const spec = chatVisualChartSpec(jsonSource);
 if (!spec) return null;
 if (spec.type === 'bar') return cvRenderBarChart(spec);
 if (spec.type === 'horizontal_bar' || spec.type === 'horizontal') return cvRenderHorizontalBarChart(spec);
 if (spec.type === 'line' || spec.type === 'area') return cvRenderLineChart(spec);
 if (spec.type === 'donut' || spec.type === 'pie') return cvRenderDonutChart(spec);
 if (spec.type === 'progress') return cvRenderProgressChart(spec);
 return null;
}
const CV_MMD_ARROW_SOURCE = '-->|-\\.\\->|==>|->>|->|---|-\\.->';
const CV_MMD_ARROW_RE = new RegExp(CV_MMD_ARROW_SOURCE);
function cvMmdNormalizeLine(line) {
 return text(line)
  .replace(/--\s+([^-]*?)\s+-->/g, (match, label) => '-->|' + label.trim() + '|')
  .replace(/-\.\s+([^.]*?)\s+\.->/g, (match, label) => '-.->|' + label.trim() + '|');
}
function cvMmdStripOuterQuotes(value) {
 const s = text(value).trim();
 if (s.length >= 2) {
  const first = s.charAt(0), last = s.charAt(s.length - 1);
  if ((first === '"' || first === "'") && first === last) return s.slice(1, -1).trim();
 }
 return s;
}
function cvMmdParseNodeToken(token) {
 let raw = text(token).trim().replace(/:::[A-Za-z0-9_.-]+\s*$/, '').trim();
 raw = cvMmdStripOuterQuotes(raw).replace(/:::[A-Za-z0-9_.-]+\s*$/, '').trim();
 if (!raw) return null;
 const base = /^([A-Za-z0-9_.-]+)/.exec(raw);
 if (!base) return null;
 const id = base[1];
 const rest = raw.slice(id.length).trim();
 if (!rest) return { id, label: id, shape: 'rect' };
 const circle = /^\(\(([\s\S]+)\)\)$/.exec(rest);
 if (circle) return { id, label: cvMmdCleanLabel(circle[1]) || id, shape: 'round' };
 const subroutine = /^\[\[([\s\S]+)\]\]$/.exec(rest);
 if (subroutine) return { id, label: cvMmdCleanLabel(subroutine[1]) || id, shape: 'rect' };
 const hexagon = /^\{\{([\s\S]+)\}\}$/.exec(rest);
 if (hexagon) return { id, label: cvMmdCleanLabel(hexagon[1]) || id, shape: 'diamond' };
 const stadium = /^\(\[([\s\S]+)\]\)$/.exec(rest);
 if (stadium) return { id, label: cvMmdCleanLabel(stadium[1]) || id, shape: 'pill' };
 const cylinder = /^\[\(([\s\S]+)\)\]$/.exec(rest);
 if (cylinder) return { id, label: cvMmdCleanLabel(cylinder[1]) || id, shape: 'rect' };
 const round = /^\((.+)\)$/.exec(rest);
 if (round) return { id, label: cvMmdCleanLabel(round[1]) || id, shape: 'round' };
 const diamond = /^\{(.+)\}$/.exec(rest);
 if (diamond) return { id, label: cvMmdCleanLabel(diamond[1]) || id, shape: 'diamond' };
 const rect = /^\[(.+)\]$/.exec(rest);
 if (rect) return { id, label: cvMmdCleanLabel(rect[1]) || id, shape: 'rect' };
 return { id, label: cvMmdCleanLabel(rest) || id, shape: 'rect' };
}
function cvMmdCleanLabel(label) {
 return cvMmdStripOuterQuotes(text(label).replace(/<br\s*\/?>/gi, '\n'));
}
function cvMmdRegisterNode(nodes, tok) {
 if (!tok || nodes.has(tok.id)) return;
 nodes.set(tok.id, { id: tok.id, label: tok.label, shape: tok.shape, w: 0, h: 0, x: 0, y: 0 });
}
function cvMmdStyle(arrow) {
 if (arrow === '-.->') return 'dashed';
 if (arrow === '==>' || arrow === '===>') return 'thick';
 if (arrow === '---') return 'none';
 return 'solid';
}
function cvMmdParseEdgeLine(line, nodes, edges) {
 const s = cvMmdNormalizeLine(line);
 const re = new RegExp(CV_MMD_ARROW_SOURCE, 'g');
 const arrows = [];
 let m;
 while ((m = re.exec(s))) {
  const arrow = { text: m[0], idx: m.index, end: m.index + m[0].length, label: '', end2: 0 };
  const after = s.slice(arrow.end);
  const labelMatch = /^\|([^|]*)\|/.exec(after);
  if (labelMatch) { arrow.label = labelMatch[1].trim(); arrow.end2 = arrow.end + labelMatch[0].length; }
  else arrow.end2 = arrow.end;
  arrows.push(arrow);
 }
 if (!arrows.length) {
  const tok = cvMmdParseNodeToken(s);
  if (tok) cvMmdRegisterNode(nodes, tok);
  return;
 }
 const parts = [];
 let pos = 0;
 for (const arrow of arrows) {
  const nodePart = s.slice(pos, arrow.idx).trim();
  if (nodePart) parts.push({ kind: 'node', text: nodePart });
  parts.push({ kind: 'arrow', arrow });
  pos = arrow.end2;
 }
 const tail = s.slice(pos).trim();
 if (tail) parts.push({ kind: 'node', text: tail });
 const tokens = parts.map(part => part.kind === 'node' ? cvMmdParseNodeToken(part.text) : null);
 tokens.forEach(tok => { if (tok) cvMmdRegisterNode(nodes, tok); });
 let pendingTok = null, pendingArrow = null;
 parts.forEach((part, idx) => {
  if (part.kind === 'arrow') { pendingArrow = part.arrow; return; }
  const tok = tokens[idx];
  if (!tok) return;
  if (pendingTok && pendingArrow && pendingTok.id !== tok.id) {
   edges.push({ from: pendingTok.id, to: tok.id, style: cvMmdStyle(pendingArrow.text), label: pendingArrow.label });
  }
  pendingTok = tok;
  pendingArrow = null;
 });
}
function cvParseMermaidFlowchart(source, dir) {
 const nodes = new Map();
 const edges = [];
 for (const rawLine of text(source).split(/\r?\n/)) {
  const line = rawLine.trim();
  if (!line || line.startsWith('%%')) continue;
  if (/^(?:flowchart|graph|subgraph|end|classDef|class|style|click|direction|linkStyle|init|title)\b/i.test(line)) continue;
  cvMmdParseEdgeLine(line, nodes, edges);
 }
 if (!nodes.size) return null;
 return { nodes: Array.from(nodes.values()), edges, dir: dir || 'TD' };
}
function cvMmdDefsMarker() {
 const defs = cvSvg('defs');
 const marker = cvSvg('marker', { id: 'cv-mmd-arrow', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' });
 marker.append(cvSvg('path', { d: 'M0,0 L10,5 L0,10 z', fill: 'var(--soft)' }));
 defs.append(marker);
 return defs;
}
function cvMmdNodeBox(node) {
 const lines = text(node.label).split('\n');
 let w = 0;
 for (const line of lines) w = Math.max(w, cvTextWidth(line, 12));
 node.lines = lines;
 node.w = Math.max(58, w + 24);
 node.h = Math.max(32, lines.length * 16 + 14);
 if (node.shape === 'diamond') { node.w += 28; node.h += 16; }
}
function cvMmdDrawNode(root, node) {
 const fill = 'var(--node-shell-bg)';
 const stroke = 'var(--node-shell-stroke)';
 if (node.shape === 'diamond') {
  const cx = node.x + node.w / 2, cy = node.y + node.h / 2;
  const pts = [
   cx + ',' + node.y,
   (node.x + node.w) + ',' + cy,
   cx + ',' + (node.y + node.h),
   node.x + ',' + cy,
  ].join(' ');
  root.append(cvSvg('polygon', { points: pts, fill, stroke, 'stroke-width': 1.4 }));
 } else {
  const rx = node.shape === 'pill' ? node.h / 2 : (node.shape === 'round' ? 14 : 8);
  root.append(cvSvg('rect', { x: node.x, y: node.y, width: node.w, height: node.h, rx, fill, stroke, 'stroke-width': 1.4 }));
 }
 const startOffset = (node.h - node.lines.length * 16) / 2 + 12;
 node.lines.forEach((line, idx) => {
  cvText(root, node.x + node.w / 2, node.y + startOffset + idx * 16, line, { 'font-size': 12, 'text-anchor': 'middle', fill: 'var(--text)' });
 });
}
function cvMmdEdgePath(a, b, dirLR) {
 if (dirLR) {
  const sx = a.x + a.w, sy = a.y + a.h / 2;
  const tx = b.x, ty = b.y + b.h / 2;
  const midX = sx + (tx - sx) / 2;
  return { d: 'M' + sx + ' ' + sy + ' H' + midX + ' V' + ty + ' H' + tx, labelX: midX, labelY: (sy + ty) / 2 };
 }
 const sx = a.x + a.w / 2, sy = a.y + a.h;
 const tx = b.x + b.w / 2, ty = b.y;
 const midY = sy + (ty - sy) / 2;
 return { d: 'M' + sx + ' ' + sy + ' V' + midY + ' H' + tx + ' V' + ty, labelX: (sx + tx) / 2, labelY: midY };
}
function cvRenderFlowchartSvg(parsed) {
 const dirLR = /LR|RL/i.test(parsed.dir || '');
 const nodes = parsed.nodes;
 const byId = new Map(nodes.map(n => [n.id, n]));
 nodes.forEach(cvMmdNodeBox);
 const edges = parsed.edges.filter(e => byId.has(e.from) && byId.has(e.to));
 const adj = new Map(), indeg = new Map();
 nodes.forEach(n => { adj.set(n.id, []); indeg.set(n.id, 0); });
 edges.forEach(e => { adj.get(e.from).push(e.to); indeg.set(e.to, indeg.get(e.to) + 1); });
 const layer = new Map();
 const queue = [];
 nodes.forEach(n => { if (!indeg.get(n.id)) { layer.set(n.id, 0); queue.push(n.id); } });
 const deg = new Map(indeg);
 while (queue.length) {
  const id = queue.shift();
  for (const next of adj.get(id)) {
   layer.set(next, Math.max(layer.get(next) || 0, (layer.get(id) || 0) + 1));
   deg.set(next, deg.get(next) - 1);
   if (deg.get(next) === 0) queue.push(next);
 }
 }
 let fallbackLayer = 0;
 nodes.forEach(n => { if (layer.has(n.id)) fallbackLayer = Math.max(fallbackLayer, layer.get(n.id)); });
 fallbackLayer += 1;
 nodes.forEach(n => { if (!layer.has(n.id)) layer.set(n.id, fallbackLayer); });
 const layerCount = Math.max.apply(null, nodes.map(n => layer.get(n.id))) + 1;
 const layers = Array.from({ length: layerCount }, () => []);
 nodes.forEach(n => layers[layer.get(n.id)].push(n));
 const margin = 16, gapNode = 26, gapLayer = 58;
 let W, H;
 if (dirLR) {
  const colW = layers.map(ns => Math.max.apply(null, ns.map(nn => nn.w)));
  const colH = layers.map(ns => ns.reduce((acc, nn) => acc + nn.h, 0) + Math.max(0, ns.length - 1) * gapNode);
  W = margin * 2 + colW.reduce((a, b) => a + b, 0) + gapLayer * (layerCount - 1);
  H = Math.max(150, Math.max.apply(null, colH) + margin * 2);
  let x = margin;
  layers.forEach((ns, li) => {
   let y = (H - colH[li]) / 2;
   ns.forEach(nn => { nn.x = x; nn.y = y; y += nn.h + gapNode; });
   x += colW[li] + gapLayer;
  });
 } else {
  const layerW = layers.map(ns => ns.reduce((acc, nn) => acc + nn.w, 0) + Math.max(0, ns.length - 1) * gapNode);
  W = Math.max(220, Math.max.apply(null, layerW.concat([0])) + margin * 2);
  let y = margin;
  layers.forEach((ns, li) => {
   let x = (W - layerW[li]) / 2;
   ns.forEach(nn => { nn.x = x; nn.y = y; x += nn.w + gapNode; });
   y += Math.max.apply(null, ns.map(nn => nn.h)) + gapLayer;
  });
  H = y - gapLayer + margin;
 }
 const root = cvSvgRoot(W, H);
 root.append(cvMmdDefsMarker());
 edges.forEach(e => {
  const a = byId.get(e.from), b = byId.get(e.to);
  const path = cvMmdEdgePath(a, b, dirLR);
  const attrs = { d: path.d, fill: 'none', stroke: 'var(--soft)', 'stroke-width': e.style === 'thick' ? 2.4 : 1.6 };
  if (e.style === 'dashed') attrs['stroke-dasharray'] = '5 5';
  if (e.style !== 'none') attrs['marker-end'] = 'url(#cv-mmd-arrow)';
  root.append(cvSvg('path', attrs));
  if (e.label) {
   const lw = cvTextWidth(e.label, 10.5) + 12;
   root.append(cvSvg('rect', { x: path.labelX - lw / 2, y: path.labelY - 9, width: lw, height: 16, rx: 8, fill: 'var(--panel-card-head)', stroke: 'var(--border)', 'stroke-width': 0.8 }));
   cvText(root, path.labelX, path.labelY + 3, e.label, { 'font-size': 10.5, 'text-anchor': 'middle', fill: 'var(--text)' });
  }
 });
 nodes.forEach(n => cvMmdDrawNode(root, n));
 return root;
}
function cvParseMermaidSequence(source) {
 const participants = [];
 const byKey = new Map();
 const msgs = [];
 const addParticipant = (key, label) => {
  const k = text(key).trim();
  if (!k || byKey.has(k)) return;
  const p = { key: k, label: cvClipText(text(label || k), 120, 11), cx: 0 };
  byKey.set(k, p);
  participants.push(p);
 };
 for (const rawLine of text(source).split(/\r?\n/)) {
  const line = rawLine.trim();
  if (!line || line.startsWith('%%')) continue;
  if (/^(?:sequenceDiagram|sequence|autonumber|activate|deactivate|note|rect|end|alt|else|opt|loop|par|and|critical|option|break|participant actor)\b/i.test(line)) {
   const pm = /^participant\s+([A-Za-z0-9_.-]+)(?:\s+as\s+([\s\S]+))?$/i.exec(line);
   if (pm) addParticipant(pm[1], pm[2] || pm[1]);
   continue;
  }
  const pm = /^participant\s+([A-Za-z0-9_.-]+)(?:\s+as\s+([\s\S]+))?$/i.exec(line);
  if (pm) { addParticipant(pm[1], pm[2] || pm[1]); continue; }
  const mm = /^([A-Za-z0-9_.]+)\s*(->>|-->>|->|-->|-\.)\s*([A-Za-z0-9_.]+)\s*:\s*([\s\S]+)$/.exec(line);
  if (mm) {
   addParticipant(mm[1]);
   addParticipant(mm[3]);
   msgs.push({ from: mm[1], to: mm[3], dashed: mm[2].startsWith('--') || mm[2] === '-.', text: cvClipText(text(mm[4]).replace(/<br\s*\/?>/gi, ' '), 460, 11) });
  }
 }
 if (!participants.length || !msgs.length) return null;
 return { participants, msgs };
}
function cvRenderSequenceSvg(parsed) {
 const colW = 170, boxW = 130, boxH = 30, margin = 16;
 const W = margin * 2 + colW * parsed.participants.length;
 const headY = margin + 6;
 const msgTop = headY + boxH + 28;
 const msgGap = 38;
 const H = msgTop + parsed.msgs.length * msgGap + 20;
 const root = cvSvgRoot(W, H);
 root.append(cvMmdDefsMarker());
 parsed.participants.forEach((p, idx) => {
  const x = margin + colW * idx + (colW - boxW) / 2;
  p.cx = x + boxW / 2;
  root.append(cvSvg('rect', { x, y: headY, width: boxW, height: boxH, rx: 8, fill: 'var(--node-shell-bg)', stroke: 'var(--node-shell-stroke)', 'stroke-width': 1.4 }));
  cvText(root, p.cx, headY + 19, p.label, { 'font-size': 11, 'font-weight': 600, 'text-anchor': 'middle', fill: 'var(--text)' });
  root.append(cvSvg('line', { x1: p.cx, x2: p.cx, y1: headY + boxH, y2: H - 12, stroke: 'var(--border)', 'stroke-width': 1, 'stroke-dasharray': '4 5' }));
 });
 const byKey = new Map(parsed.participants.map(p => [p.key, p]));
 parsed.msgs.forEach((msg, idx) => {
  const a = byKey.get(msg.from), b = byKey.get(msg.to);
  if (!a || !b) return;
  const y = msgTop + idx * msgGap;
  const attrs = { stroke: 'var(--soft)', 'stroke-width': 1.5, 'marker-end': 'url(#cv-mmd-arrow)' };
  if (msg.dashed) attrs['stroke-dasharray'] = '5 5';
  if (a === b) {
   root.append(cvSvg('path', Object.assign({ d: 'M' + a.cx + ' ' + y + ' h 28 v 16 h -28', fill: 'none' }, attrs)));
   cvText(root, a.cx + 36, y + 11, msg.text, { 'font-size': 11, fill: 'var(--text)' });
  } else {
   root.append(cvSvg('line', Object.assign({ x1: a.cx, y1: y, x2: b.cx, y2: y }, attrs)));
   cvText(root, (a.cx + b.cx) / 2, y - 6, msg.text, { 'font-size': 11, 'text-anchor': 'middle', fill: 'var(--text)' });
  }
 });
 return root;
}
function renderMermaidVisualSvg(source) {
 const src = text(source).trim();
 if (!src || src.length > 60000) return null;
 let header = '';
 for (const rawLine of src.split(/\r?\n/)) {
  const line = rawLine.trim();
  if (!line || line.startsWith('%%')) continue;
  header = line;
  break;
 }
 if (/^(?:flowchart|graph)\b/i.test(header)) {
  const dirMatch = /^(?:flowchart|graph)\s+([A-Za-z]{2})\b/i.exec(header);
  const dir = dirMatch ? dirMatch[1].toUpperCase() : 'TD';
  const parsed = cvParseMermaidFlowchart(src, dir);
  return parsed ? cvRenderFlowchartSvg(parsed) : null;
 }
 if (/^(?:sequencediagram|sequence\b)/i.test(header)) {
  const parsed = cvParseMermaidSequence(src);
  return parsed ? cvRenderSequenceSvg(parsed) : null;
 }
 return null;
}
const CHAT_VISUAL_TAGS = new Set(['svg', 'chart', 'hubbot-chart', 'mermaid', 'diagram']);
// Validates that an inline chart payload (`{...}` or `JSON({...})`) closes cleanly
// with no trailing prose after its matching delimiter (linear-time, string-aware).
function isCompleteInlineChartBody(raw) {
 const s = text(raw).trim();
 if (!s) return false;
 const jsonWrap = /^JSON[ \t]*\(/i.exec(s);
 let start = -1;
 let allowSemi = false;
 if (jsonWrap) {
  if (!/^[ \t]*\{/.test(s.slice(jsonWrap[0].length))) return false;
  start = jsonWrap[0].length - 1;
  allowSemi = true;
 } else if (s[0] === '{') {
  start = 0;
 } else {
  return false;
 }
 const stack = [];
 let i = start;
 while (i < s.length) {
  const ch = s[i];
  if (ch === '"' || ch === "'") {
   const quote = ch;
   i++;
   while (i < s.length) {
    if (s[i] === '\\') { i += 2; continue; }
    if (s[i] === quote) { i++; break; }
    i++;
   }
   continue;
  }
  if (ch === '(') stack.push(')');
  else if (ch === '{') stack.push('}');
  else if (ch === '[') stack.push(']');
  else if (ch === ')' || ch === '}' || ch === ']') {
   if (!stack.length || stack.pop() !== ch) return false;
   if (!stack.length) {
    const tail = s.slice(i + 1).trim();
    return allowSemi ? (tail === '' || tail === ';') : tail === '';
   }
  }
  i++;
 }
 return false;
}
// Linear-time line scanner returning visual fence ranges [{start, end, tag, body}].
// Tracks outer non-visual fences (```md, ```text, ```hubbot-card, ````md, plain ```)
// so nested ```chart examples stay ordinary code/prose and are never stripped for TTS.
function scanChatVisualFenceRanges(rawText) {
 const s = text(rawText);
 const ranges = [];
 if (!s) return ranges;
 const lines = [];
 let pos = 0;
 while (pos <= s.length) {
  const nl = s.indexOf('\n', pos);
  if (nl === -1) {
   lines.push({ start: pos, end: s.length, text: s.slice(pos) });
   break;
  }
  const hasCr = nl > pos && s[nl - 1] === '\r';
  const lineEnd = hasCr ? nl - 1 : nl;
  lines.push({ start: pos, end: lineEnd, text: s.slice(pos, lineEnd) });
  pos = nl + 1;
 }
 const isClosingTicks = (lineText, minTicks) => {
  const m = /^[ \t]*(`{3,})[ \t]*$/.exec(lineText);
  return !!m && m[1].length >= minTicks;
 };
 for (let i = 0; i < lines.length; ) {
  const line = lines[i];
  const open = /^[ \t]*(`{3,})(.*)$/.exec(line.text);
  if (!open) { i++; continue; }
  const ticks = open[1].length;
  const rest = open[2];
  const inlineMatch = ticks === 3
   ? /^[ \t]*(chart|hubbot-chart)[ \t]+((?:JSON[ \t]*\(|\{).*)$/i.exec(rest)
   : null;
  if (inlineMatch) {
   let closeIdx = -1;
   for (let j = i + 1; j < lines.length; j++) {
    if (isClosingTicks(lines[j].text, ticks)) { closeIdx = j; break; }
    if (/^[ \t]*`{3,}[ \t]*\S/.test(lines[j].text)) break;
   }
   if (closeIdx !== -1) {
    const bodyParts = [inlineMatch[2]];
    for (let j = i + 1; j < closeIdx; j++) bodyParts.push(lines[j].text);
    const body = bodyParts.join('\n').trim();
    if (isCompleteInlineChartBody(body)) {
     ranges.push({
      start: line.start,
      end: lines[closeIdx].end,
      tag: inlineMatch[1].toLowerCase(),
      body,
     });
     i = closeIdx + 1;
     continue;
    }
   }
   i++;
   continue;
  }
  const trimmedRest = rest.trim();
  const tag = trimmedRest ? trimmedRest.toLowerCase().split(/\s+/)[0] : '';
  const isVisualTag = CHAT_VISUAL_TAGS.has(tag) && /^[ \t]*(?:svg|chart|hubbot-chart|mermaid|diagram)[ \t]*$/i.test(rest);
  let closeIdx = -1;
  for (let j = i + 1; j < lines.length; j++) {
   if (isClosingTicks(lines[j].text, ticks)) { closeIdx = j; break; }
  }
  if (isVisualTag) {
   const endIdx = closeIdx !== -1 ? closeIdx : lines.length - 1;
   const bodyEnd = closeIdx !== -1 ? closeIdx : lines.length;
   const bodyParts = [];
   for (let j = i + 1; j < bodyEnd; j++) bodyParts.push(lines[j].text);
   ranges.push({
    start: line.start,
    end: lines[endIdx].end,
    tag,
    body: bodyParts.join('\n'),
   });
   i = endIdx + 1;
   continue;
  }
  i = closeIdx !== -1 ? closeIdx + 1 : lines.length;
 }
 return ranges;
}
function messageHasVisualBlocks(rawText) {
 const s = text(rawText);
 if (!s) return false;
 if (scanChatVisualFenceRanges(s).length > 0) return true;
 if (/^\s*<svg[\s>]/im.test(s)) return true;
 return false;
}
function stripChatVisualFencesForSpeech(rawText) {
 const s = text(rawText);
 const ranges = scanChatVisualFenceRanges(s);
 if (!ranges.length) return s;
 let out = '';
 let cursor = 0;
 for (const r of ranges) {
  if (r.start < cursor) continue;
  out += s.slice(cursor, r.start) + ' ';
  cursor = r.end;
 }
 return out + s.slice(cursor);
}
const chatVisualLbState = { open: false, kind: '', source: '', title: '', lastFocus: null, scale: 1 };
function chatVisualLightboxEl() { return document.getElementById('chatVisualLightbox'); }
function setChatVisualLbScale(scale) {
 chatVisualLbState.scale = scale;
 const zoom = document.getElementById('chatVisualLightboxZoom');
 if (zoom) zoom.setAttribute('style', 'transform:scale(' + scale + ')');
}
function closeChatVisualLightbox() {
 const lb = chatVisualLightboxEl();
 if (!lb) return;
 lb.hidden = true;
 chatVisualLbState.open = false;
 try { if (typeof lb.close === 'function' && lb.open) lb.close(); } catch {}
 const prev = chatVisualLbState.lastFocus;
 if (prev && typeof prev.focus === 'function') { try { prev.focus(); } catch {} }
 chatVisualLbState.lastFocus = null;
}
function openChatVisualLightbox(opts) {
 wireChatVisualLightbox();
 const lb = chatVisualLightboxEl();
 if (!lb) return;
 chatVisualLbState.kind = text(opts && opts.kind);
 chatVisualLbState.source = text(opts && opts.source);
 chatVisualLbState.title = text(opts && opts.title);
 chatVisualLbState.lastFocus = document.activeElement || null;
 const stage = document.getElementById('chatVisualLightboxStage');
 if (stage) {
  stage.replaceChildren();
  const zoom = document.createElement('div');
  zoom.id = 'chatVisualLightboxZoom';
  zoom.className = 'cv-lb-zoom';
  const svgNode = chatVisualLbState.kind === 'chart' ? renderChartVisualSvg(chatVisualLbState.source)
   : (chatVisualLbState.kind === 'mermaid' ? renderMermaidVisualSvg(chatVisualLbState.source)
   : renderSanitizedSvgElement(chatVisualLbState.source));
  if (svgNode) zoom.append(svgNode);
  else zoom.append(el('div', 'cv-empty', t('시각 요소를 표시할 수 없습니다.', 'Cannot render this visual.')));
  stage.append(zoom);
 }
 const titleEl = document.getElementById('chatVisualLightboxTitle');
 if (titleEl) titleEl.textContent = chatVisualLbState.title || (chatVisualLbState.kind === 'chart' ? t('차트', 'Chart') : (chatVisualLbState.kind === 'mermaid' ? t('다이어그램', 'Diagram') : 'SVG'));
 setChatVisualLbScale(1);
 lb.hidden = false;
 chatVisualLbState.open = true;
 try { if (typeof lb.showModal === 'function') lb.showModal(); } catch {}
 const closeBtn = document.getElementById('chatVisualLightboxClose');
 if (closeBtn && typeof closeBtn.focus === 'function') { try { closeBtn.focus(); } catch {} }
}
function wireChatVisualLightbox() {
 const lb = chatVisualLightboxEl();
 if (!lb || lb.dataset.cvLbInit === '1') return;
 lb.dataset.cvLbInit = '1';
 lb.addEventListener('click', event => { if (event.target === lb) closeChatVisualLightbox(); });
 lb.addEventListener('cancel', event => { event.preventDefault(); closeChatVisualLightbox(); });
 const closeBtn = document.getElementById('chatVisualLightboxClose');
 if (closeBtn) closeBtn.addEventListener('click', () => closeChatVisualLightbox());
 const zoomIn = document.getElementById('chatVisualLbZoomIn');
 if (zoomIn) zoomIn.addEventListener('click', () => setChatVisualLbScale(Math.min(4, chatVisualLbState.scale * 1.25)));
 const zoomOut = document.getElementById('chatVisualLbZoomOut');
 if (zoomOut) zoomOut.addEventListener('click', () => setChatVisualLbScale(Math.max(0.4, chatVisualLbState.scale / 1.25)));
 const zoomReset = document.getElementById('chatVisualLbZoomReset');
 if (zoomReset) zoomReset.addEventListener('click', () => setChatVisualLbScale(1));
 document.addEventListener('keydown', event => {
  if (!chatVisualLbState.open) return;
  if (event.key !== 'Escape' && event.key !== 'Esc') return;
  event.preventDefault();
  closeChatVisualLightbox();
 });
}
function buildChatVisualCard(kind, source) {
 const card = el('div', 'chat-visual-card');
 const head = el('div', 'chat-visual-head');
 const isChart = kind === 'chart';
 const isMermaid = kind === 'mermaid' || kind === 'diagram';
 const badgeLabel = isChart ? t('차트', 'Chart') : (isMermaid ? t('다이어그램', 'Diagram') : 'SVG');
 head.append(el('span', 'chat-visual-badge', badgeLabel));
 let title = '';
 if (isChart) {
  const spec = chatVisualChartSpec(source);
  if (spec) title = spec.title;
 }
 if (title) head.append(el('span', 'chat-visual-title', title));
 const acts = el('div', 'chat-visual-acts');
 const codeBtn = el('button', 'chat-visual-btn', t('코드', 'Code'));
 codeBtn.type = 'button';
 codeBtn.setAttribute('aria-label', t('코드 보기', 'View code'));
 codeBtn.title = t('코드 보기', 'View code');
 const copyBtn = el('button', 'chat-visual-btn', t('복사', 'Copy'));
 copyBtn.type = 'button';
 copyBtn.setAttribute('aria-label', t('복사', 'Copy'));
 copyBtn.title = t('복사', 'Copy');
 const zoomBtn = el('button', 'chat-visual-btn', t('확대', 'Expand'));
 zoomBtn.type = 'button';
 zoomBtn.setAttribute('aria-label', t('확대', 'Expand'));
 zoomBtn.title = t('확대', 'Expand');
 acts.append(codeBtn, copyBtn, zoomBtn);
 head.append(acts);
 const stage = el('div', 'chat-visual-stage');
 const pre = el('pre', 'kt-code-block');
 pre.append(el('code', '', source));
 pre.hidden = true;
 card.append(head, stage, pre);
 let svgNode = null;
 try {
  svgNode = isChart ? renderChartVisualSvg(source) : (isMermaid ? renderMermaidVisualSvg(source) : renderSanitizedSvgElement(source));
 } catch { svgNode = null; }
 if (svgNode) {
  stage.append(svgNode);
 } else {
  stage.hidden = true;
  pre.hidden = false;
  codeBtn.hidden = true;
  zoomBtn.hidden = true;
  stage.append(el('div', 'cv-empty', t('렌더링할 수 없어 원본 코드를 표시합니다.', 'Cannot render — showing source.')));
 }
 let showingCode = false;
 codeBtn.addEventListener('click', event => {
  event.stopPropagation();
  showingCode = !showingCode;
  stage.hidden = showingCode;
  pre.hidden = !showingCode;
  codeBtn.textContent = showingCode ? t('보기', 'View') : t('코드', 'Code');
 });
 copyBtn.addEventListener('click', event => {
  event.stopPropagation();
  if (typeof copyPlainText === 'function') copyPlainText(source, copyBtn);
 });
 zoomBtn.addEventListener('click', event => {
  event.stopPropagation();
  openChatVisualLightbox({ kind: isChart ? 'chart' : (isMermaid ? 'mermaid' : 'svg'), source, title });
 });
 return card;
}
// --- Chat visual card: sanitized SVG · chart · Mermaid renderer (end) ---

// --- W4: persisted compact room list sidebar (#ktmSidebarCompactBtn / .is-side-compact) ---
// Toggles the desktop sidebar between the full 276px list and the 188px
// compact rail. The state persists in localStorage ('1'/'0') and is
// re-applied on load. W6: the toggle is icon-only (inline SVG in the
// markup), so this sync updates aria-pressed/aria-label/title only and
// never writes the button content; a textContent write would wipe the icon.
const KTM_SIDEBAR_COMPACT_KEY = 'peers_bridge.ktmSidebarCompact';
function ktmSidebarCompactStored() {
 try { return localStorage.getItem(KTM_SIDEBAR_COMPACT_KEY) === '1'; } catch (e) { return false; }
}
function applyKtmSidebarCompact(compact, opts) {
 const persist = !opts || opts.persist !== false;
 const dlg = $('messengerDialog'), btn = $('ktmSidebarCompactBtn');
 if (!dlg) return;
 dlg.classList.toggle('is-side-compact', compact);
 if (btn) {
  const label = compact
   ? t('대화방 목록 넓게 보기', 'Show the wide room list')
   : t('대화방 목록 좁게 보기', 'Show the narrow room list');
  btn.setAttribute('aria-pressed', String(compact));
  btn.setAttribute('aria-label', label);
  btn.title = label;
 }
 if (persist) {
  try { localStorage.setItem(KTM_SIDEBAR_COMPACT_KEY, compact ? '1' : '0'); } catch (e) {}
 }
}
if ($('ktmSidebarCompactBtn')) {
 $('ktmSidebarCompactBtn').addEventListener('click', () => {
  const dlg = $('messengerDialog');
  applyKtmSidebarCompact(!(dlg && dlg.classList.contains('is-side-compact')));
 });
}
applyKtmSidebarCompact(ktmSidebarCompactStored(), { persist: false });

// --- W7: unread->read 2-stage settling ---
const KTM_ROOM_SETTLE_TIMEOUT_MS = 4000;
const KTM_ROOM_FLIP_DURATION_MS = 150;
const ktmRoomSettleState = new Map();
let ktmRoomFlipBeforeTops = null;
let ktmRoomFlipScheduled = false;
function ktmIsReducedMotion() {
 return Boolean((typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) || (typeof document !== 'undefined' && document.documentElement && document.documentElement.classList.contains('reduced-motion')));
}
function ktmReadRowUnreadCount(item, roomId) {
 // Exact live count beats the 99+-clamped dot text so unread regrowth is always detected.
 if (typeof roomRawMessages === 'function' && typeof unreadForMe === 'function') {
  try {
   const cfg = typeof roomConfig === 'function' ? roomConfig(roomId) : null;
   const raw = cfg ? roomRawMessages(cfg) : null;
   if (Array.isArray(raw)) return unreadForMe(raw).length;
  } catch {}
 }
 if (item && item.classList.contains('has-unread')) {
  const dot = item.querySelector('.unread-dot');
  return parseInt(dot && dot.textContent, 10) || 1;
 }
 return 0;
}
function ktmClearRoomSettleDom(roomId) {
 const item = document.querySelector(`#ktmRoomList .ktm-room-item[data-room-id="${CSS.escape(roomId)}"]`);
 if (!item) return;
 item.classList.remove('is-read-settling');
 const pill = item.querySelector('.ktm-read-settle-pill');
 if (pill) pill.remove();
 const wrap = item.closest('.ktm-room-row-wrap');
 if (wrap) {
  const bar = wrap.querySelector('.ktm-read-settle-bar');
  if (bar) bar.remove();
 }
}
function ktmApplyRoomSettleDom(item, startedAt) {
 if (!item) return;
 item.classList.add('is-read-settling');
 const sub = item.querySelector('.ktm-room-sub');
 if (sub && !sub.querySelector('.ktm-read-settle-pill')) {
  sub.append(el('span', 'ktm-read-settle-pill', typeof t === 'function' ? t('✓ 읽음', '✓ Read') : '✓ 읽음'));
 }
 const wrap = item.closest('.ktm-room-row-wrap');
 if (wrap && !wrap.querySelector('.ktm-read-settle-bar')) {
  const bar = el('i', 'ktm-read-settle-bar');
  bar.setAttribute('aria-hidden', 'true');
  if (startedAt != null) {
   const elapsed = Math.max(0, Date.now() - startedAt);
   if (elapsed > 0) bar.style.animationDelay = `-${elapsed}ms`;
  }
  wrap.append(bar);
 }
}
function ktmRoomSettleBegin(roomId) {
 if (!roomId || ktmIsReducedMotion()) return;
 const item = document.querySelector(`#ktmRoomList .ktm-room-item[data-room-id="${CSS.escape(String(roomId))}"]`);
 if (!item || !item.classList.contains('has-unread')) return;
 const prev = ktmRoomSettleState.get(roomId);
 if (prev && prev.timer) clearTimeout(prev.timer);
 const startedAt = Date.now();
 const unreadCount = ktmReadRowUnreadCount(item, roomId);
 const timer = setTimeout(() => {
  ktmRoomSettleState.delete(roomId);
  ktmClearRoomSettleDom(roomId);
 }, KTM_ROOM_SETTLE_TIMEOUT_MS);
 ktmRoomSettleState.set(roomId, { startedAt, unreadCount, timer });
 ktmApplyRoomSettleDom(item, startedAt);
}
function ktmRoomListFlipCapture() {
 if (ktmRoomSettleState.size === 0) return;
 const list = document.getElementById('ktmRoomList');
 if (!list) return;
 const listRect = list.getBoundingClientRect();
 const scrollTop = list.scrollTop || 0;
 const tops = new Map();
 for (const wrap of list.querySelectorAll('.ktm-room-row-wrap')) {
  const item = wrap.querySelector('.ktm-room-item[data-room-id]');
  const rid = item ? item.dataset.roomId : '';
  if (!rid) continue;
  const rect = wrap.getBoundingClientRect();
  if (rect.height <= 0) continue;
  tops.set(rid, rect.top - listRect.top + scrollTop);
 }
 ktmRoomFlipBeforeTops = tops;
 if (!ktmRoomFlipScheduled) {
  ktmRoomFlipScheduled = true;
  queueMicrotask(ktmRoomListFlipPlay);
 }
}
function ktmRoomListFlipPlay() {
 ktmRoomFlipScheduled = false;
 const beforeTops = ktmRoomFlipBeforeTops;
 ktmRoomFlipBeforeTops = null;
 if (ktmRoomSettleState.size === 0) return;
 const list = document.getElementById('ktmRoomList');
 if (!list) return;
 let settledCount = 0;
 for (const [roomId, entry] of Array.from(ktmRoomSettleState.entries())) {
  const item = list.querySelector(`.ktm-room-item[data-room-id="${CSS.escape(String(roomId))}"]`);
  if (item && item.classList.contains('has-unread')) {
   const nextCount = ktmReadRowUnreadCount(item, roomId);
   if (nextCount > entry.unreadCount) {
    if (entry.timer) clearTimeout(entry.timer);
    ktmRoomSettleState.delete(roomId);
   } else if (!ktmIsReducedMotion()) {
    ktmApplyRoomSettleDom(item, entry.startedAt);
   }
  } else {
   if (entry.timer) clearTimeout(entry.timer);
   ktmRoomSettleState.delete(roomId);
   settledCount++;
  }
 }
 if (settledCount === 0 || ktmIsReducedMotion() || !beforeTops || beforeTops.size === 0) return;
 const listRect = list.getBoundingClientRect();
 const scrollTop = list.scrollTop || 0;
 const moved = [];
 for (const wrap of list.querySelectorAll('.ktm-room-row-wrap')) {
  const item = wrap.querySelector('.ktm-room-item[data-room-id]');
  const rid = item ? item.dataset.roomId : '';
  if (!rid) continue;
  const before = beforeTops.get(rid);
  if (before == null) continue;
  const rect = wrap.getBoundingClientRect();
  if (rect.height <= 0) continue;
  const after = rect.top - listRect.top + scrollTop;
  const dy = before - after;
  if (Math.abs(dy) >= 1) moved.push({ wrap, dy });
 }
 if (moved.length === 0) return;
 for (const { wrap, dy } of moved) {
  wrap.classList.remove('ktm-flip-settling');
  wrap.style.transform = `translateY(${dy}px)`;
 }
 void list.offsetWidth;
 requestAnimationFrame(() => {
  for (const { wrap } of moved) {
   wrap.classList.add('ktm-flip-settling');
   wrap.style.transform = '';
   let cleaned = false;
   const cleanup = () => {
    if (cleaned) return;
    cleaned = true;
    wrap.classList.remove('ktm-flip-settling');
    wrap.removeEventListener('transitionend', onEnd);
    clearTimeout(fallbackTimer);
   };
   const onEnd = ev => { if (ev && ev.target === wrap && ev.propertyName === 'transform') cleanup(); };
   const fallbackTimer = setTimeout(cleanup, KTM_ROOM_FLIP_DURATION_MS + 100);
   wrap.addEventListener('transitionend', onEnd);
  }
 });
}

function ktmShouldHideGhostTaskRoom(room, opts) {
 const o = opts || {};
 if (!room || room.is_ghost !== true) return false;
 if (o.isActive === true || (o.activeRoomId && o.activeRoomId === room.id)) return false;
 if (Number(o.unreadCnt ?? o.unreadCount ?? 0) > 0) return false;
 if (Number(o.pendingApprovals ?? 0) > 0) return false;
 if (o.hasDraft === true) return false;
 if (o.pinned === true || o.isPinned === true) return false;
 return true;
}
