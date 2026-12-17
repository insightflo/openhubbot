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
 $('ktmRoomSearchInput').addEventListener('input', () => {
  ktmRoomSearchState.query = $('ktmRoomSearchInput').value;
  ktmRoomSearchState.index = 0;
  syncKtmRoomSearchHighlights(true);
 });
 $('ktmRoomSearchInput').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.isComposing) {
   event.preventDefault();
   stepKtmRoomSearch(event.shiftKey ? -1 : 1);
  } else if (event.key === 'Escape') {
   event.preventDefault();
   event.stopPropagation();
   closeKtmRoomSearch(true);
  }
 });
}
if ($('ktmRoomSearchPrev')) $('ktmRoomSearchPrev').addEventListener('click', () => stepKtmRoomSearch(-1));
if ($('ktmRoomSearchNext')) $('ktmRoomSearchNext').addEventListener('click', () => stepKtmRoomSearch(1));
if ($('ktmRoomSearchClose')) $('ktmRoomSearchClose').addEventListener('click', () => closeKtmRoomSearch(true));
$('ktmNewGroup').addEventListener('click',() => showGroupEditor(null,[]));
$('ktmGroupCancel').addEventListener('click',hideGroupEditor);
$('ktmPickOnline').addEventListener('click',() => {
 const onlineSet = new Set(botPeers().filter(online).map(p => p.id));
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
 if (existsInCustom) {
  customRooms = customRooms.map(r => r.id === targetEditId ? {...r,name,members,bot_relay} : r);
  activeRoomId = targetEditId;
 } else {
  customRooms = [{id:roomId,name,members,bot_relay},...customRooms];
  activeRoomId = roomId;
 }
 saveCustomRooms(); syncRoomDraftOnSwitch(activeRoomId); hideGroupEditor(); renderMessenger(true);
 try {
  if (existsInCustom) {
   await api('/api/rooms/' + encodeURIComponent(targetEditId), {method:'PATCH', body:JSON.stringify({name,members,bot_relay})});
  } else {
   await api('/api/rooms', {method:'POST', body:JSON.stringify({id:roomId,name,members,bot_relay})});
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
 focusBoardTask(tid);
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
 found.scrollIntoView({behavior: reduceMotion ? 'auto' : 'smooth', block:'center'});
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
 if (!doc || doc.querySelector('parsererror')) return null;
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
function renderSanitizedSvgElement(rawSvg) {
 const src = text(rawSvg).trim();
 if (!src || src.length > 250000) return null;
 let doc = null;
 try { doc = new DOMParser().parseFromString(src, 'image/svg+xml'); } catch { return null; }
 if (!doc || !doc.documentElement) return null;
 const root = doc.documentElement;
 if (String(root.tagName || '').toLowerCase().replace(/^.*:/, '') !== 'svg') return null;
 try {
  if (typeof doc.querySelector === 'function' && doc.querySelector('parsererror')) return null;
 } catch {}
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
function chatVisualChartSpec(source) {
 let raw = null;
 try { raw = JSON.parse(text(source)); } catch { return null; }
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
function messageHasVisualBlocks(rawText) {
 const s = text(rawText);
 if (!s) return false;
 if (/```[ \t]*(?:svg|chart|hubbot-chart|mermaid|diagram)[ \t]*\n/i.test(s)) return true;
 if (/^\s*<svg[\s>]/im.test(s)) return true;
 return false;
}
function stripChatVisualFencesForSpeech(rawText) {
 return text(rawText)
  .replace(/```[ \t]*(?:svg|chart|hubbot-chart|mermaid|diagram)[ \t]*\n[\s\S]*?(?:\r?\n```|$)/gi, ' ');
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

function renderMentionParagraph(rawText, bubbleEl = null) {
 const str = text(rawText);
 const lines = str.split(/\r?\n/);
 const blocks = [];
 let textBuf = [];
 const flushText = () => {
  if (!textBuf.length) return;
  const joined = textBuf.join('\n').replace(/^\n+|\n+$/g,'');
  if (joined) blocks.push({type:'text', content:joined});
  textBuf = [];
 };
 for (let i = 0; i < lines.length; ) {
  const line = lines[i];
  // 1) Fenced code / mermaid / svg block
  if (/^\s*```/.test(line)) {
   flushText();
   const fenceLang = line.replace(/^\s*```/,'').trim().toLowerCase().split(/\s+/)[0] || '';
   const codeLines = [];
   i++;
   while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) { codeLines.push(lines[i]); i++; }
   if (i < lines.length) i++;
   const content = codeLines.join('\n');
   const trimmedContent = content.trim();
   if (fenceLang === 'mermaid' || fenceLang === 'diagram') {
    blocks.push({type:'mermaid', content:trimmedContent});
   } else if (fenceLang === 'chart' || fenceLang === 'hubbot-chart') {
    blocks.push({type:'chart', content:trimmedContent});
   } else if (fenceLang === 'svg' || ((fenceLang === '' || fenceLang === 'xml' || fenceLang === 'html') && /^<svg[\s>]/i.test(trimmedContent) && /<\/svg>\s*$/i.test(trimmedContent))) {
    blocks.push({type:'svg', content:trimmedContent});
   } else {
    blocks.push({type:'code', lang: fenceLang || 'code', content});
   }
   continue;
  }
  // 1b) Raw inline <svg ...>...</svg> block without code fence
  if (/^\s*<svg[\s>]/i.test(line)) {
   let endIdx = -1;
   for (let j = i; j < Math.min(lines.length, i + 400); j++) {
    if (/<\/svg>/i.test(lines[j])) { endIdx = j; break; }
   }
   if (endIdx !== -1) {
    flushText();
    const rawSvg = lines.slice(i, endIdx + 1).join('\n').trim();
    blocks.push({type:'svg', content:rawSvg});
    i = endIdx + 1;
    continue;
   }
  }
  // 2) GFM Markdown table (header + separator row + >=0 body rows)
  if (i + 1 < lines.length) {
   const headCells = splitMdTableRow(line);
   const aligns = headCells && headCells.length >= 2 ? parseMdTableAlign(lines[i + 1]) : null;
   if (aligns && Math.abs(headCells.length - aligns.length) <= 1) {
    flushText();
    const rows = [];
    i += 2;
    while (i < lines.length) {
     const nextLine = lines[i];
     if (!nextLine.trim() || /^\s*```/.test(nextLine) || !nextLine.includes('|')) break;
     const rowCells = splitMdTableRow(nextLine);
     if (!rowCells || rowCells.length < 2) break;
     rows.push(rowCells);
     i++;
    }
    blocks.push({type:'table', headers:headCells, aligns, rows});
    continue;
   }
  }
  textBuf.push(line);
  i++;
 }
 flushText();
 if (!blocks.length) return el('p','kt-text');
 if (blocks.length === 1 && blocks[0].type === 'text') {
  // Gate: single text blocks must still run heading detection so `### Title` never leaks raw hashes.
  const nodes = renderRichTextNodes(blocks[0].content);
  if (!nodes.length) return el('p','kt-text');
  if (nodes.length === 1 && nodes[0].className === 'kt-text') return nodes[0];
  const single = el('div','kt-rich-body');
  single.append(...nodes);
  return single;
 }
 const root = el('div','kt-rich-body');
 let hasRichBlock = false;
 for (const blk of blocks) {
  if (blk.type === 'text') {
   root.append(...renderRichTextNodes(blk.content));
  } else if (blk.type === 'code') {
   hasRichBlock = true;
   const card = el('div', 'kt-code-card');
   const head = el('div', 'kt-code-head');
   head.append(el('span', 'kt-code-lang', blk.lang || 'code'));
   const codeActs = el('div', 'kt-code-acts');
   const expandCodeBtn = el('button', 'kt-code-expand', t('⤢ 확대', '⤢ Inspect'));
   expandCodeBtn.type = 'button';
   expandCodeBtn.dataset.codeExpand = 'code';
   const expandLbl = t('코드 아티팩트 크게 보기', 'Inspect code artifact');
   expandCodeBtn.setAttribute('aria-label', expandLbl);
   expandCodeBtn.title = expandLbl;
   expandCodeBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    if (typeof openCodeArtifactDialog === 'function') {
     openCodeArtifactDialog({ kind: 'code', lang: blk.lang || 'code', source: blk.content, triggerEl: expandCodeBtn });
    }
   });
   const copyCodeBtn = el('button', 'kt-code-copy', t('복사', 'Copy'));
   copyCodeBtn.type = 'button';
   copyCodeBtn.setAttribute('aria-label', t('코드 복사', 'Copy code'));
   copyCodeBtn.title = t('코드 복사', 'Copy code');
   copyCodeBtn.addEventListener('click', ev => { ev.stopPropagation(); copyPlainText(blk.content, copyCodeBtn); });
   codeActs.append(expandCodeBtn, copyCodeBtn);
   const jsonParsed = (/^jsonc?$/i.test(blk.lang || '') && typeof tryParsePrettyJson === 'function') ? tryParsePrettyJson(blk.content) : { ok: false, value: null };
   const pre = el('pre','kt-code-block');
   pre.append(el('code','',blk.content));
   let jsonTreeWrap = null;
   if (jsonParsed.ok && typeof renderPrettyJsonTreeDom === 'function') {
    const jsonToggleBtn = el('button', 'kt-json-toggle', t('JSON 트리', 'JSON Tree'));
    jsonToggleBtn.type = 'button';
    jsonToggleBtn.setAttribute('aria-pressed', 'false');
    jsonToggleBtn.setAttribute('aria-label', t('JSON 트리와 원본 코드 전환', 'Toggle JSON Tree and Raw view'));
    jsonTreeWrap = el('div', 'kt-json-tree');
    jsonTreeWrap.hidden = true;
    jsonToggleBtn.addEventListener('click', ev => {
     ev.stopPropagation();
     const showTree = jsonTreeWrap.hidden;
     if (showTree && !jsonTreeWrap.childNodes.length) {
      jsonTreeWrap.append(renderPrettyJsonTreeDom(jsonParsed.value, 0, JSON_TREE_MAX_DEPTH));
     }
     jsonTreeWrap.hidden = !showTree;
     pre.hidden = showTree;
     jsonToggleBtn.setAttribute('aria-pressed', String(showTree));
     jsonToggleBtn.textContent = showTree ? t('원본 Raw', 'Raw') : t('JSON 트리', 'JSON Tree');
    });
    codeActs.prepend(jsonToggleBtn);
   }
   head.append(codeActs);
   card.append(head, pre);
   if (jsonTreeWrap) card.append(jsonTreeWrap);
   root.append(card);
  } else if (blk.type === 'svg' || blk.type === 'mermaid' || blk.type === 'chart') {
   hasRichBlock = true;
   root.append(buildChatVisualCard(blk.type === 'chart' ? 'chart' : (blk.type === 'svg' ? 'svg' : 'mermaid'), blk.content));
  } else if (blk.type === 'table') {
   hasRichBlock = true;
   const wrap = el('div','kt-table-wrap');
   const colCount = Math.max(blk.headers.length, blk.aligns.length, ...blk.rows.map(r => r.length));
   let curRows = blk.rows.slice();
   let sortCol = -1, sortDir = 'asc';
   const tools = el('div', 'kt-table-tools');
   tools.append(el('span', 'kt-read-chip', t(curRows.length + '행', curRows.length + ' rows')));
   const csvBtn = el('button', 'kt-table-csv-btn', t('📊 CSV 복사', '📊 Copy CSV'));
   csvBtn.type = 'button';
   csvBtn.setAttribute('aria-label', t('표를 CSV 형식으로 복사', 'Copy table as CSV'));
   csvBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    const csv = typeof markdownTableToCsv === 'function' ? markdownTableToCsv(blk.headers, curRows) : '';
    copyPlainText(csv, csvBtn);
   });
   tools.append(csvBtn);
   wrap.append(tools);
   const table = el('table','kt-table');
   const thead = document.createElement('thead');
   const htr = document.createElement('tr');
   const tbody = document.createElement('tbody');
   const renderTableRows = () => {
    tbody.replaceChildren();
    for (const r of curRows) {
     const tr = document.createElement('tr');
     for (let c = 0; c < colCount; c++) {
      const td = document.createElement('td');
      if (blk.aligns[c] && blk.aligns[c] !== 'left') td.style.textAlign = blk.aligns[c];
      appendInlineRich(td, r[c] ?? '');
      tr.append(td);
     }
     tbody.append(tr);
    }
   };
   const thNodes = [];
   for (let c = 0; c < colCount; c++) {
    const th = document.createElement('th');
    th.className = 'is-sortable';
    th.tabIndex = 0;
    th.setAttribute('aria-sort', 'none');
    if (blk.aligns[c] && blk.aligns[c] !== 'left') th.style.textAlign = blk.aligns[c];
    const toggleSort = ev => {
     ev.stopPropagation();
     if (sortCol === c) sortDir = sortDir === 'asc' ? 'desc' : 'asc';
     else { sortCol = c; sortDir = 'asc'; }
     if (typeof sortMarkdownTableRows === 'function') curRows = sortMarkdownTableRows(blk.rows, c, sortDir);
     thNodes.forEach((n, idx) => n.setAttribute('aria-sort', idx === c ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'));
     renderTableRows();
    };
    th.addEventListener('click', toggleSort);
    th.addEventListener('keydown', ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggleSort(ev); } });
    appendInlineRich(th, blk.headers[c] ?? '');
    thNodes.push(th);
    htr.append(th);
   }
   thead.append(htr);
   table.append(thead);
   if (curRows.length) { renderTableRows(); table.append(tbody); }
   wrap.append(table);
   root.append(wrap);
  }
 }
 if (hasRichBlock && bubbleEl) bubbleEl.classList.add('has-table');
 return root;
}
function extractMessageChoices(rawText) {
 const normalized = text(rawText).replace(/\r\n?/g, '\n');
 if (!normalized.trim()) return {bodyText: normalized, choices: []};
 const lines = normalized.split('\n');
 let hdrIdx = -1;
 for (let i = lines.length - 1; i >= 0; i--) {
  if (/^\s*(?:\*\*|__)?\s*\[\s*(?:선택지|choices?|options?)\s*\]\s*(?:\*\*|__)?\s*[:：]?\s*$/i.test(lines[i])) {
   hdrIdx = i;
   break;
  }
 }
 if (hdrIdx < 0) return {bodyText: normalized, choices: []};
 const tail = lines.slice(hdrIdx + 1).map(l => l.trim()).filter(Boolean);
 if (!tail.length || tail.length > 8) return {bodyText: normalized, choices: []};
 const choices = [];
 for (const line of tail) {
  if (/^```/.test(line)) return {bodyText: normalized, choices: []};
  const cleaned = line.replace(/^(?:[-*•·]|(?:\d{1,2}[.)]))\s+/, '').trim();
  if (!cleaned || cleaned.length > 120) return {bodyText: normalized, choices: []};
  if (!choices.includes(cleaned)) choices.push(cleaned);
 }
 if (!choices.length) return {bodyText: normalized, choices: []};
 return {bodyText: lines.slice(0, hdrIdx).join('\n').trimEnd(), choices};
}
// --- HubBot report card parser & renderer (start) ---
const HUBBOT_CARD_STATUS_TOKENS = [
 { tone: 'danger', label: '막힘', pattern: 'blocked|막힘' },
 { tone: 'review', label: '리뷰 중', pattern: 'review|리뷰\\s*중|검토\\s*중' },
 { tone: 'info', label: '진행 중', pattern: 'in_progress|in\\s*progress|진행\\s*중' },
 { tone: 'success', label: '완료', pattern: 'done|completed|완료' },
 { tone: 'neutral', label: '대기 중', pattern: 'queued|todo|pending|대기\\s*중' },
];
const HRC_TONE_LABELS = { info: '진행 중', review: '리뷰 중', neutral: '대기 중', success: '완료', danger: '막힘', warn: '주의' };
const HRC_TONES = ['info', 'review', 'neutral', 'success', 'danger', 'warn'];
const HRC_BOUNDARY = '[\\s·|,;:\\[\\]()\\-—]';
function normalizeHubBotCardTone(value, fallback) {
 const key = text(value).trim().toLowerCase();
 // Accept the mobile/web alias spellings the LLM emits (`warning`, `error`).
 const alias = key === 'warning' ? 'warn' : (key === 'error' ? 'danger' : key);
 return HRC_TONES.includes(alias) ? alias : (fallback || 'neutral');
}
function stripHubBotDecor(value) {
 return text(value)
  .replace(/[\u{1F000}-\u{1FAFF}\u{2190}-\u{21FF}\u{2300}-\u{23FF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu, ' ')
  .replace(/\s+/g, ' ')
  .trim();
}
function hubBotCardCleanRowText(value) {
 return text(value).replace(/^[\s>|·•*_~—–-]+/, '').replace(/[\s|·•*_~—–-]+$/, '').trim();
}
// Leading decorative mark -> (tone, badge) for plain-string `items[]` entries.
const HUBBOT_CARD_STRING_MARKS = [
 { marks: ['\u2705', '\u2714', '\u2713', '\u{1F7E2}'], tone: 'success', badge: '완료' },
 { marks: ['\u{1F6A8}', '\u26D4', '\u{1F534}', '\u{1F6D1}'], tone: 'danger', badge: '막힘' },
 { marks: ['\u26A0', '\u{1F7E1}', '\u{1F536}', '\u2757'], tone: 'warning', badge: '주의' },
 { marks: ['\u23F3', '\u23F1', '\u{1F550}', '\u{1F551}', '\u{1F552}'], tone: 'review', badge: '리뷰 중' },
];
function hubBotCardStringMark(value) {
 const src = text(value).trim();
 if (!src) return null;
 for (const entry of HUBBOT_CARD_STRING_MARKS) {
  for (const mark of entry.marks) if (src.startsWith(mark)) return entry;
 }
 return null;
}
function hubBotCardItemFromString(value) {
 const src = text(value).trim();
 const title = stripHubBotDecor(src);
 if (!title) return null;
 const mark = hubBotCardStringMark(src);
 return {
  id: '',
  title,
  meta: '',
  badge: mark ? mark.badge : '메모',
  tone: mark ? mark.tone : 'neutral',
 };
}
function hubBotCardCalloutFromString(value) {
 let body = stripHubBotDecor(hubBotCardCleanRowText(text(value)));
 if (!body) return null;
 const split = /^([^:：]{1,24})[:：]\s*([\s\S]+)$/.exec(body);
 if (split && /^(?:결론|요약|정리|summary|conclusion|note|참고)$/i.test(hubBotCardCleanRowText(split[1]))) {
  body = hubBotCardCleanRowText(split[2]);
 }
 if (!body) return null;
 return { tone: 'warning', title: '요약', body };
}
function matchHubBotCardStatus(value) {
 const src = text(value);
 for (const token of HUBBOT_CARD_STATUS_TOKENS) {
  const re = new RegExp('(^|' + HRC_BOUNDARY + ')(?:' + token.pattern + ')(?=$|' + HRC_BOUNDARY + ')', 'i');
  const m = re.exec(src);
  if (!m) continue;
  const lead = m[1] ? m[1].length : 0;
  return { index: m.index + lead, length: m[0].length - lead, tone: token.tone, label: token.label };
 }
 return null;
}
function parseHubBotCardTaskLine(line) {
 const m = /^(?:[-*•·]\s*)?#(\d{1,6})\b([\s\S]*)$/.exec(text(line).trim());
 if (!m) return null;
 const rest = m[2];
 const status = matchHubBotCardStatus(rest);
 if (!status) return null;
 const title = hubBotCardCleanRowText(rest.slice(0, status.index));
 const meta = hubBotCardCleanRowText(rest.slice(status.index + status.length));
 return { id: m[1], title: title || ('업무 #' + m[1]), meta, badge: status.label, tone: status.tone };
}
function parseHubBotCardCalloutLine(line) {
 const src = text(line).trim().replace(/^>\s*/, '');
 if (!src) return null;
 const marked = /[\u26A0\uFE0F]/.test(src);
 const keyword = /(문제점|문제\s*점|조정|주의)/.exec(src);
 const cleaned = stripHubBotDecor(src);
 if (!marked && !/^(?:문제점|문제\s*점|조정|주의)/.test(cleaned)) return null;
 const split = /^([^:：]{1,24})[:：]\s*(.+)$/.exec(cleaned);
 const fallbackTitle = keyword ? keyword[1].replace(/\s+/g, ' ') : '주의';
 const title = split ? hubBotCardCleanRowText(split[1]) : fallbackTitle;
 const body = split ? hubBotCardCleanRowText(split[2]) : hubBotCardCleanRowText(cleaned);
 if (!title && !body) return null;
 return { tone: 'warn', title: title || '주의', body };
}
function hubBotCardSubtitle(items) {
 const counts = { info: 0, review: 0, neutral: 0, success: 0, danger: 0 };
 for (const item of items) if (item && counts[item.tone] != null) counts[item.tone] += 1;
 const parts = ['info', 'review', 'neutral', 'success', 'danger']
  .filter(tone => counts[tone] > 0)
  .map(tone => HRC_TONE_LABELS[tone] + ' ' + counts[tone]);
 return '총 ' + items.length + '건' + (parts.length ? ' · ' + parts.join(' · ') : '');
}
function normalizeHubBotCardSpec(value) {
 const src = value && typeof value === 'object' && !Array.isArray(value) ? value : {};
 const items = (Array.isArray(src.items) ? src.items : []).slice(0, 12).map((item, index) => {
  // Real LLM output frequently emits `items: ["✅ ...", "⏳ ..."]`.
  if (typeof item === 'string') return hubBotCardItemFromString(item);
  const row = item && typeof item === 'object' ? item : {};
  return {
   id: text(row.id != null ? row.id : String(index + 1)).trim(),
   title: text(row.title).trim(),
   meta: text(row.meta).trim(),
   badge: text(row.badge).trim(),
   tone: normalizeHubBotCardTone(row.tone, 'neutral'),
  };
 }).filter(Boolean).filter(row => row.title);
 let callout = null;
 if (typeof src.callout === 'string') {
  callout = hubBotCardCalloutFromString(src.callout);
 } else if (src.callout && typeof src.callout === 'object') {
  const title = text(src.callout.title).trim();
  const body = text(src.callout.body).trim();
  if (title || body) callout = { tone: normalizeHubBotCardTone(src.callout.tone, 'warn'), title, body };
 }
 const actions = (Array.isArray(src.actions) ? src.actions : []).slice(0, 2).map((action, index) => {
  const row = action && typeof action === 'object' ? action : {};
  const label = text(row.label).trim() || text(row.prompt).trim();
  return {
   label,
   prompt: text(row.prompt).trim() || label,
   action: text(row.action).trim() || 'send',
   primary: typeof row.primary === 'boolean' ? row.primary : index === 0,
  };
 }).filter(action => action.label || action.prompt);
 const title = text(src.title).trim();
 const subtitle = text(src.subtitle).trim();
 const metrics = (Array.isArray(src.metrics) ? src.metrics : []).map(value => text(value).trim()).filter(Boolean).slice(0, 4);
 if (!title && !subtitle && !items.length && !callout && !actions.length && !metrics.length) return null;
 return { title, subtitle, metrics, items, callout, actions };
}
function hubBotCardFenceCount(value) {
 const hits = text(value).match(/```/g);
 return hits ? hits.length : 0;
}
function sanitizeHubBotCardPayload(value) {
 let body = text(value).replace(/\r\n?/g, '\n').trim();
 // Models sometimes repeat the fence opener or leave a trailing ``` inside.
 for (let guard = 0; guard < 4; guard += 1) {
  const next = body
   .replace(/^```[ \t]*/i, '')
   .replace(/^hubbot-card[ \t]*\n?/i, '')
   .trim();
  if (next === body) break;
  body = next;
 }
 return body.replace(/```[ \t]*$/, '').trim();
}
function extractHubBotCardFence(source) {
 const raw = text(source).replace(/\r\n?/g, '\n');
 const marker = /```[ \t]*hubbot-card[ \t]*\n/i.exec(raw);
 if (!marker) return null;
 const payloadStart = marker.index + marker[0].length;
 const close = raw.indexOf('```', payloadStart);
 const payloadEnd = close < 0 ? raw.length : close;
 let start = marker.index;
 let end = close < 0 ? raw.length : close + 3;
 // Unwrap an extra ``` fence wrapped around the whole hubbot-card block.
 const before = raw.slice(0, start);
 const outerOpen = /```[ \t]*\n[ \t\n]*$/.exec(before);
 if (outerOpen && hubBotCardFenceCount(before.slice(0, outerOpen.index)) % 2 === 0) {
  const outerClose = /^[ \t\n]*```/.exec(raw.slice(end));
  if (outerClose) {
   start = outerOpen.index;
   end += outerClose[0].length;
  }
 }
 return {
  payload: sanitizeHubBotCardPayload(raw.slice(payloadStart, payloadEnd)),
  raw: raw.slice(start, end),
  before: raw.slice(0, start),
  after: raw.slice(end),
 };
}
function extractHubBotCardFencedSpec(source) {
 const fence = extractHubBotCardFence(source);
 if (!fence || !fence.payload) return null;
 let parsed = null;
 try { parsed = JSON.parse(fence.payload); } catch { return null; }
 return normalizeHubBotCardSpec(parsed);
}
function parseHubBotCardFallback(source) {
 const fence = extractHubBotCardFence(source);
 if (!fence) return null;
 if (extractHubBotCardFencedSpec(source)) return null;
 return fence;
}
function autoParseHubBotReportCard(source) {
 const lines = text(source).replace(/\r\n?/g, '\n').split('\n');
 const items = [];
 let title = '';
 let callout = null;
 let inFence = false;
 for (const rawLine of lines) {
  const line = text(rawLine).trim();
  if (/^```/.test(line)) { inFence = !inFence; continue; }
  if (inFence) continue;
  if (!line) continue;
  if (/^\[\s*(?:선택지|choices?|options?)\s*\]\s*[:：]?\s*$/i.test(line)) break;
  const task = parseHubBotCardTaskLine(line);
  if (task) { items.push(task); continue; }
  const warn = parseHubBotCardCalloutLine(line);
  if (warn) { if (!callout) callout = warn; continue; }
  if (!title && !items.length && !callout) {
   const candidate = stripHubBotDecor(line.replace(/^#{1,6}\s+/, '').replace(/^[-*•>]\s*/, ''));
   if (candidate && candidate.length <= 80) title = candidate;
  }
 }
 if (!items.length) return null;
 const choices = extractMessageChoices(source).choices.slice(0, 2);
 const actions = choices.map((choice, index) => ({ label: choice, prompt: choice, action: 'send', primary: index === 0 }));
 return { title: title || '업무 현황', subtitle: hubBotCardSubtitle(items), items, callout, actions };
}
function parseHubBotReportCard(rawText) {
 const normalized = text(rawText).replace(/\r\n?/g, '\n');
 if (!normalized.trim()) return null;
 const fenced = extractHubBotCardFencedSpec(normalized);
 if (fenced) return fenced;
 return autoParseHubBotReportCard(normalized);
}
function createHubBotCardAlertIcon() {
 const ns = 'http://www.w3.org/2000/svg';
 const node = document.createElementNS(ns, 'svg');
 node.setAttribute('class', 'hrc-callout-ico');
 node.setAttribute('viewBox', '0 0 24 24');
 node.setAttribute('fill', 'none');
 node.setAttribute('stroke', 'currentColor');
 node.setAttribute('stroke-width', '1.9');
 node.setAttribute('stroke-linecap', 'round');
 node.setAttribute('stroke-linejoin', 'round');
 node.setAttribute('aria-hidden', 'true');
 node.setAttribute('focusable', 'false');
 const outline = document.createElementNS(ns, 'path');
 outline.setAttribute('d', 'M12 3.6 21.2 20H2.8L12 3.6Z');
 const stem = document.createElementNS(ns, 'path');
 stem.setAttribute('d', 'M12 9.4v4.2');
 const dot = document.createElementNS(ns, 'circle');
 dot.setAttribute('cx', '12');
 dot.setAttribute('cy', '16.8');
 dot.setAttribute('r', '0.95');
 dot.setAttribute('fill', 'currentColor');
 dot.setAttribute('stroke', 'none');
 node.appendChild(outline);
 node.appendChild(stem);
 node.appendChild(dot);
 return node;
}
function renderHubBotReportCard(spec, handlers) {
 const options = handlers && typeof handlers === 'object' ? handlers : {};
 const data = spec && typeof spec === 'object' ? spec : {};
 const card = document.createElement('div');
 card.className = 'hrc-card';
 card.setAttribute('role', 'group');
 const title = text(data.title).trim();
 if (title) {
  const titleNode = el('div', 'hrc-title');
  titleNode.textContent = title;
  card.append(titleNode);
 }
 const subtitle = text(data.subtitle).trim();
 const metrics = (Array.isArray(data.metrics) ? data.metrics : []).map(value => text(value).trim()).filter(Boolean).slice(0, 4);
 if (subtitle || metrics.length) {
  const metaRow = el('div', 'hrc-meta-row');
  if (subtitle) {
   const subtitleNode = el('div', 'hrc-subtitle');
   subtitleNode.textContent = subtitle;
   metaRow.append(subtitleNode);
  }
  for (const metric of metrics) metaRow.append(el('span', 'hrc-metric-chip', metric));
  card.append(metaRow);
 }
 const items = Array.isArray(data.items) ? data.items : [];
 if (items.length) {
  const list = el('div', 'hrc-task-list');
  for (const item of items) {
   const row = el('div', 'hrc-task-row');
   const main = el('div', 'hrc-task-main');
   const id = text(item && item.id).trim().replace(/^#/, '');
   const name = text(item && item.title).trim();
   const labelNode = el('span', 'hrc-task-label');
   labelNode.textContent = [id ? '#' + id : '', name].filter(Boolean).join(' ');
   main.append(labelNode);
   const meta = text(item && item.meta).trim();
   if (meta) {
    const metaNode = el('span', 'hrc-task-meta');
    metaNode.textContent = meta;
    main.append(metaNode);
   }
   row.append(main);
   const tone = normalizeHubBotCardTone(item && item.tone, 'neutral');
   const pill = el('span', 'hrc-status-pill is-' + tone);
   const statusDot = document.createElement('span');
   statusDot.className = 'hrc-status-dot';
   statusDot.setAttribute('aria-hidden', 'true');
   pill.appendChild(statusDot);
   const pillLabel = document.createElement('span');
   pillLabel.className = 'hrc-status-lbl';
   pillLabel.textContent = text(item && item.badge).trim() || HRC_TONE_LABELS[tone] || '';
   pill.appendChild(pillLabel);
   row.append(pill);
   list.append(row);
  }
  card.append(list);
 }
 const callout = data.callout && typeof data.callout === 'object' ? data.callout : null;
 const calloutTitle = callout ? text(callout.title).trim() : '';
 const calloutBody = callout ? text(callout.body).trim() : '';
 if (callout && (calloutTitle || calloutBody)) {
  const tone = normalizeHubBotCardTone(callout.tone, 'warn');
  const box = el('div', 'hrc-callout is-' + tone);
  box.setAttribute('role', 'note');
  const bodyWrap = el('div', 'hrc-callout-body');
  if (calloutTitle) bodyWrap.append(el('div', 'hrc-callout-title', calloutTitle));
  if (calloutBody) bodyWrap.append(el('p', 'hrc-callout-text', calloutBody));
  box.append(createHubBotCardAlertIcon(), bodyWrap);
  card.append(box);
 }
 const actions = (Array.isArray(data.actions) ? data.actions : [])
  .slice(0, 2)
  .filter(action => action && (text(action.label).trim() || text(action.prompt).trim()));
 if (actions.length) {
  const row = el('div', 'hrc-cta-row' + (actions.length === 1 ? ' is-single' : ''));
  actions.forEach((action, index) => {
   const label = text(action.label).trim() || text(action.prompt).trim();
   const primary = typeof action.primary === 'boolean' ? action.primary : index === 0;
   const btn = el('button', 'hrc-btn ' + (primary ? 'hrc-btn-primary' : 'hrc-btn-secondary'), label);
   btn.type = 'button';
   btn.dataset.hrcAction = text(action.action).trim() || 'send';
   btn.addEventListener('click', event => {
    event.stopPropagation();
    const prompt = text(action.prompt).trim() || label;
    if (typeof options.onSend === 'function') options.onSend(prompt, action);
   });
   row.append(btn);
  });
  card.append(row);
 }
 return card;
}
function sendHubBotCardPrompt(promptText) {
 const prompt = text(promptText).trim();
 if (!prompt || typeof $ !== 'function') return;
 const inp = $('ktmInput');
 if (!inp) return;
 inp.value = prompt;
 if (typeof updateKtmTargetSummary === 'function') updateKtmTargetSummary();
 const form = $('ktmForm');
 if (form && typeof form.requestSubmit === 'function') form.requestSubmit();
}
function renderHubBotCardFallbackNote(fence) {
 const payload = text(fence && fence.payload).trim();
 const box = document.createElement('details');
 box.className = 'hrc-raw-fallback';
 const summary = document.createElement('summary');
 summary.className = 'hrc-raw-fallback-summary';
 summary.textContent = typeof t === 'function'
  ? t('구조화 카드 형식 오류 — 원문 보기', 'Malformed structured card — view raw')
  : '구조화 카드 형식 오류 — 원문 보기';
 box.append(summary);
 if (payload) {
  const pre = document.createElement('pre');
  pre.className = 'hrc-raw-fallback-pre';
  pre.textContent = payload;
  box.append(pre);
 }
 return box;
}
// --- HubBot report card parser & renderer (end) ---
function extractYouTubeIds(rawText) {
 const ids = [], re = /https?:\/\/(?:www\.|m\.)?(?:youtube\.com\/(?:watch\?(?:[^\s&#]*&)*v=|shorts\/|embed\/)|youtu\.be\/)([A-Za-z0-9_-]{11})\b/g;
 let m;
 while ((m = re.exec(text(rawText))) !== null && ids.length < 2) {
  if (!ids.includes(m[1])) ids.push(m[1]);
 }
 return ids;
}
function renderYouTubeCards(rawText) {
 const ids = extractYouTubeIds(rawText);
 if (!ids.length) return null;
 const frag = document.createDocumentFragment();
 for (const id of ids) {
  const card = el('button','kt-yt-card'); card.type = 'button'; card.title = t('클릭하여 YouTube 영상 바로 재생','Click to play YouTube video');
  const thumb = document.createElement('img'); thumb.className = 'kt-yt-thumb'; thumb.loading = 'lazy'; thumb.alt = 'YouTube preview';
  thumb.src = 'https://i.ytimg.com/vi/' + id + '/hqdefault.jpg';
  const play = el('span','kt-yt-play',t('▶ YouTube 바로 재생','▶ Play YouTube'));
  card.append(thumb,play);
  card.addEventListener('click',event => {
   event.stopPropagation();
   const iframe = document.createElement('iframe');
   iframe.className = 'kt-yt-frame';
   iframe.src = 'https://www.youtube-nocookie.com/embed/' + id + '?autoplay=1';
   iframe.allow = 'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture';
   iframe.allowFullscreen = true;
   iframe.referrerPolicy = 'strict-origin-when-cross-origin';
   card.replaceWith(iframe);
  });
  frag.append(card);
 }
 return frag;
}
const ogPreviewCache = new Map();
function extractPreviewUrls(rawText) {
 const urls = [], re = /https?:\/\/[^\s<>"]+/g;
 let m;
 while ((m = re.exec(text(rawText))) !== null && urls.length < 2) {
  let url = m[0];
  while (url.length > 8 && /[.,!?;:)\]}'"]$/.test(url)) url = url.slice(0,-1);
  if (/^https?:\/\/(?:www\.|m\.)?(?:youtube\.com\/(?:watch|shorts|embed)|youtu\.be\/)/i.test(url)) continue;
  if (!urls.includes(url)) urls.push(url);
 }
 return urls;
}
function buildOgCardElement(data, fallbackUrl) {
 const a = document.createElement('a');
 a.className = 'kt-og-card';
 a.href = data.url || fallbackUrl;
 a.target = '_blank'; a.rel = 'noopener noreferrer';
 a.addEventListener('click',event => { event.preventDefault(); event.stopPropagation(); openLinkWithSafetyCheck(data.url || fallbackUrl, data.title || data.site_name || data.domain || fallbackUrl); });
 if (data.image) {
  const img = document.createElement('img');
  img.className = 'kt-og-img'; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer';
  img.alt = text(data.title || data.domain || '');
  img.src = data.image;
  img.addEventListener('error',() => img.remove());
  a.append(img);
 }
 const body = el('div','kt-og-body');
 if (data.title) body.append(el('div','kt-og-title',data.title));
 if (data.description) body.append(el('div','kt-og-desc',data.description));
 const site = [data.site_name, data.domain].filter(Boolean).filter((v,i,arr) => arr.indexOf(v) === i).join(' · ');
 if (site) body.append(el('div','kt-og-site',site));
 a.append(body);
 return a;
}
function fetchOgPreviewCached(url) {
 const existing = ogPreviewCache.get(url);
 if (existing) return existing;
 const entry = {status:'loading',data:null};
 ogPreviewCache.set(url, entry);
 api('/api/link-preview?url=' + encodeURIComponent(url)).then(data => {
  if (data && data.ok && (data.title || data.image)) {
   entry.status = 'ready'; entry.data = data;
   renderMessengerIfOpen(); refreshOpenPairPopover();
  } else {
   entry.status = 'none';
  }
 }).catch(() => { entry.status = 'none'; });
 return entry;
}
function renderOgCards(rawText) {
 const urls = extractPreviewUrls(rawText);
 if (!urls.length) return null;
 const frag = document.createDocumentFragment();
 let added = 0;
 for (const url of urls) {
  const entry = fetchOgPreviewCached(url);
  if (entry.status === 'ready' && entry.data) {
   frag.append(buildOgCardElement(entry.data, url));
   added += 1;
  }
 }
 return added ? frag : null;
}
$('mlbClose').addEventListener('click',() => $('mediaLightbox').close());
$('mediaLightbox').addEventListener('click',event => { if (event.target === $('mediaLightbox')) $('mediaLightbox').close(); });
function addKtmFiles(fileList) {
 const incoming = [...(fileList || [])].filter(Boolean);
 if (!incoming.length) return;
 ktmPendingFiles = [...ktmPendingFiles, ...incoming].slice(0, MAX_FILES);
 renderKtmFiles();
 status('ktmStatus','');
}
(() => {
 const main = document.querySelector('.ktm-main'), overlay = $('ktmDropOverlay');
 if (!main || !overlay) return;
 let depth = 0;
 const hasFiles = ev => ev.dataTransfer && [...(ev.dataTransfer.types || [])].includes('Files');
 main.addEventListener('dragenter',ev => { if (!hasFiles(ev) || roomConfig(activeRoomId).type === 'history') return; ev.preventDefault(); depth += 1; overlay.hidden = false; });
 main.addEventListener('dragover',ev => { if (!hasFiles(ev) || roomConfig(activeRoomId).type === 'history') return; ev.preventDefault(); ev.dataTransfer.dropEffect = 'copy'; });
 main.addEventListener('dragleave',ev => { if (!hasFiles(ev)) return; depth = Math.max(0, depth - 1); if (!depth) overlay.hidden = true; });
 main.addEventListener('drop',ev => {
  depth = 0; overlay.hidden = true;
  if (roomConfig(activeRoomId).type === 'history') return;
  if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
   ev.preventDefault();
   addKtmFiles(ev.dataTransfer.files);
   $('ktmInput').focus();
  }
 });
})();
$('ktmInput').addEventListener('paste',event => {
 const items = event.clipboardData && event.clipboardData.items ? [...event.clipboardData.items] : [];
 const pasted = [];
 for (const item of items) {
  if (item.kind !== 'file') continue;
  const f = item.getAsFile();
  if (!f) continue;
  if (!f.name || f.name === 'image.png') {
   const ext = (f.type.split('/')[1] || 'png').replace(/[^a-z0-9]/gi,'') || 'png';
   const stamp = new Date().toTimeString().slice(0,8).replace(/:/g,'');
   try { pasted.push(new File([f], 'pasted-' + stamp + '.' + ext, {type: f.type || 'image/png'})); }
   catch { pasted.push(f); }
  } else pasted.push(f);
 }
 if (pasted.length) { event.preventDefault(); addKtmFiles(pasted); }
});
function mentionCandidatesForRoom(cfg, query = '') {
 if (!cfg || (cfg.type !== 'all' && cfg.type !== 'group' && cfg.type !== 'peer_pair')) return [];
 const q = text(query).trim().toLowerCase();
 const list = [];
 if (!q || '전체'.includes(q) || 'all'.includes(q)) {
  list.push({id:'__all__',label:t('전체','all'),sub:t('방 전체 멤버','Everyone in room'),color:'',isAll:true,isOnline:true});
 }
 const members = cfg.members.map(id => peers().find(p => p.id === id)).filter(Boolean);
 members.sort((a,b) => (online(a) ? 0 : 1) - (online(b) ? 0 : 1) || peerLabel(a).localeCompare(peerLabel(b)));
 for (const peer of members) {
  const label = peerLabel(peer), alias = text(peer.alias || peer.id);
  if (q && !label.toLowerCase().includes(q) && !alias.toLowerCase().includes(q)) continue;
  list.push({id:peer.id,label,sub:alias !== label ? alias : '',color:colorForEndpoint(peer.id),isAll:false,isOnline:online(peer)});
 }
 return list;
}
function resolveReplyTargetPeerId(replyObj, cfg) {
 const senderId = replyObj ? (replyObj.fromId != null ? replyObj.fromId : replyObj.from_id) : null;
 if (!senderId || isMeSender(senderId)) return null;
 const rawId = text(senderId).trim();
 if (!rawId) return null;
 const activeTargets = cfg && Array.isArray(cfg.sendTargets) ? cfg.sendTargets : [];
 const peer = peers().find(p => p.id === rawId);
 let targetId = rawId;
 if (peer && isHost(peer)) {
  const children = hostChildren(peer.id);
  const inActiveTargets = activeTargets.length
   ? children.find(c => activeTargets.includes(c.id) && !isMuted(c))
   : null;
  if (!inActiveTargets) return null;
  targetId = inActiveTargets.id;
 }
 const targetPeer = peers().find(p => p.id === targetId);
 if (isMuted(targetPeer)) return null;
 if (activeTargets.length && !activeTargets.includes(targetId)) return null;
 return targetId;
}
function resolveEffectiveTargets(textVal, cfg, replyObj = ktmReplyTo) {
 if (!cfg || (cfg.type !== 'all' && cfg.type !== 'group' && cfg.type !== 'peer_pair')) return {targets:cfg ? cfg.sendTargets : [],mentioned:false,replyScoped:false};
 const str = text(textVal);
 const replyPeerId = resolveReplyTargetPeerId(replyObj, cfg);
 if (!str.includes('@')) {
  if (replyPeerId) return {targets:[replyPeerId],mentioned:false,replyScoped:true};
  return {targets:cfg.sendTargets,mentioned:false,replyScoped:false};
 }
 const members = cfg.members.map(id => peers().find(p => p.id === id)).filter(Boolean);
 // Build sorted name tokens (longest first so "@OpenBot-Mac-Rep" matches before shorter names).
 const tokens = [];
 for (const peer of members) {
  const label = peerLabel(peer).trim(), alias = text(peer.alias || '').trim();
  if (label) tokens.push({key:label.toLowerCase(),id:peer.id});
  if (alias && alias.toLowerCase() !== label.toLowerCase()) tokens.push({key:alias.toLowerCase(),id:peer.id});
 }
 tokens.sort((a,b) => b.key.length - a.key.length);
 const picked = [];
 let sawAll = false;
 const re = /(?:^|\s)@([^\s@]+)/g;
 let match;
 while ((match = re.exec(str)) !== null) {
  const raw = match[1].replace(/[.,!?:;]+$/,'').toLowerCase();
  if (!raw) continue;
  if (raw === '전체' || raw === 'all') { sawAll = true; continue; }
  const found = tokens.find(t => t.key === raw);
  if (found && !picked.includes(found.id)) picked.push(found.id);
 }
 if (sawAll) return {targets:cfg.sendTargets,mentioned:false,replyScoped:false};
 if (picked.length) return {targets:picked,mentioned:true,replyScoped:false};
 if (replyPeerId) return {targets:[replyPeerId],mentioned:false,replyScoped:true};
 return {targets:cfg.sendTargets,mentioned:false,replyScoped:false};
}
function updateKtmTargetSummary(cfg = roomConfig(activeRoomId)) {
 if (!cfg || cfg.type === 'history') return;
 const input = $('ktmInput'), res = resolveEffectiveTargets(input ? input.value : '', cfg);
 const targetNames = res.targets.map(id => displayName(id));
 const targetBar = $('ktmTargetSummary');
 targetBar.replaceChildren(document.createTextNode(t('받는 대상: ','To: ')));
 const objectNoteOnly = cfg.type === 'object_thread' && !res.targets.length;
 if (res.mentioned) targetBar.append(el('span','ktm-mention-pill',t('@멘션 지정','@mention')));
 else if (res.replyScoped) targetBar.append(el('span','ktm-reply-pill',t('↩ 답글 대상만','↩ Reply target only')));
 if (objectNoteOnly) {
  targetBar.append(el('span','ktm-object-note-pill',t('객체 메모','Object note')));
  targetBar.append(el('strong','',t('봇 깨우기 없음','No bot wake-up')));
 } else if (!targetNames.length) {
  const isDirectMuted = cfg.type === 'direct' && cfg.members.length === 1 && isMuted(peers().find(p => p.id === cfg.members[0]));
  targetBar.append(el('strong','',isDirectMuted ? t('일시정지됨 (재개 후 전송 가능)','Paused (resume to send)') : t('없음 (온라인 봇이 없습니다)','None (no online bots)')));
 }
 else if (targetNames.length === 1) targetBar.append(el('strong','',targetNames[0]));
 else targetBar.append(el('strong','',t(targetNames.length + '명 동시 지시', targetNames.length + ' bots')),document.createTextNode(' (' + clipText(targetNames.join(', '),42) + ')'));
 $('ktmSend').disabled = !res.targets.length && !objectNoteOnly;
}
// --- Group Opinion Summary (1-click bundle & send to one chosen agent) ---
function hideSummaryPanel() {
 const panel = $('ktmSummaryPanel');
 if (panel) panel.hidden = true;
 if ($('ktmSummarizeBtn')) $('ktmSummarizeBtn').setAttribute('aria-expanded', 'false');
}
function collectGroupSummaryItems(cfg, scope = 'latest_round') {
 const allMsgs = messengerMessagePool(cfg ? cfg.id : '');
 const roomIdx = buildRoomIndex(allMsgs);
 const raw = roomRawMessages(cfg, roomIdx);
 const timeline = groupRoomTimeline(raw, cfg, roomIdx.map).filter(it => {
  const body = text(it.text).trim();
  if (!body) return false;
  if (body.startsWith('[그룹 의견 정리 요청') || body.startsWith('[Group opinion summary')) return false;
  return true;
 });
 if (!timeline.length) return [];
 if (scope === 'all_room') return timeline;
 if (scope === 'last_10') return timeline.slice(-10);
 if (scope === 'last_30') return timeline.slice(-30);
 // latest_round: find latest human message that has at least 1 bot reply after it (or latest human message).
 let startIdx = -1;
 for (let i = timeline.length - 1; i >= 0; i--) {
  if (!isMeSender(timeline[i].fromId)) continue;
  const hasBotAfter = timeline.slice(i + 1).some(it => !isMeSender(it.fromId));
  if (hasBotAfter) { startIdx = i; break; }
  if (startIdx < 0) startIdx = i;
 }
 return startIdx >= 0 ? timeline.slice(startIdx) : timeline.slice(-10);
}
function populateSummaryAgents(cfg) {
 const sel = $('ktmSumAgent'); if (!sel) return;
 const prev = sel.value;
 sel.replaceChildren();
 const roomSet = new Set(cfg.members || []);
 const allBots = botPeers();
 const inRoom = allBots.filter(b => roomSet.has(b.id)).sort((a,b) => (online(a) ? 0 : 1) - (online(b) ? 0 : 1));
 const outside = allBots.filter(b => !roomSet.has(b.id) && online(b));
 const addOpts = (parent, list) => {
  for (const b of list) {
   const opt = document.createElement('option');
   opt.value = b.id;
   opt.textContent = (online(b) ? '🟢 ' : '⚪ ') + peerLabel(b);
   parent.append(opt);
  }
 };
 if (inRoom.length) {
  const g1 = document.createElement('optgroup'); g1.label = t('이 방 에이전트','Agents in this room');
  addOpts(g1, inRoom); sel.append(g1);
 }
 if (outside.length) {
  const g2 = document.createElement('optgroup'); g2.label = t('기타 온라인 에이전트','Other online agents');
  addOpts(g2, outside); sel.append(g2);
 }
 if (prev && [...sel.options].some(o => o.value === prev)) sel.value = prev;
}
function refreshSummaryPreview() {
 const cfg = roomConfig(activeRoomId);
 const scope = $('ktmSumScope') ? $('ktmSumScope').value : 'latest_round';
 const items = collectGroupSummaryItems(cfg, scope);
 const preview = $('ktmSumPreview'), sendBtn = $('ktmSumSend'), sel = $('ktmSumAgent');
 if (!preview) return;
 const meCount = items.filter(it => isMeSender(it.fromId)).length;
 const botItems = items.filter(it => !isMeSender(it.fromId));
 const botNames = [...new Set(botItems.map(it => displayName(it.fromId, it.fromAlias)))];
 if (!items.length) {
  preview.textContent = t('정리할 대화 메시지가 아직 없습니다.','No messages to summarize yet.');
 } else if (!botItems.length) {
  preview.textContent = t('포함: 질문 ' + meCount + '건 · 봇 의견 0건 (아직 봇 답변이 없습니다)','Included: ' + meCount + ' question(s), 0 bot replies yet');
 } else {
  preview.textContent = t(
   '포함: 질문 ' + meCount + '건 · 봇 의견 ' + botItems.length + '건 (' + botNames.join(', ') + ')',
   'Included: ' + meCount + ' question(s), ' + botItems.length + ' bot replies (' + botNames.join(', ') + ')'
  );
 }
 if (sendBtn) sendBtn.disabled = !items.length || !(sel && sel.value);
}
function openSummaryPanel() {
 const cfg = roomConfig(activeRoomId);
 if (cfg.type !== 'group' && cfg.type !== 'all') return;
 const panel = $('ktmSummaryPanel'); if (!panel) return;
 populateSummaryAgents(cfg);
 const promptInput = $('ktmSumPrompt');
 if (promptInput && !promptInput.value.trim()) {
  promptInput.value = t(
   '아래 그룹 대화방에 모인 에이전트별 의견을 공통점·차이점·핵심 결론 순으로 한 번에 정리해 줘.',
   'Summarize the opinions gathered in this group room by common points, differences, and key recommendation.'
  );
 }
 refreshSummaryPreview();
 panel.hidden = false;
 if ($('ktmSummarizeBtn')) $('ktmSummarizeBtn').setAttribute('aria-expanded', 'true');
 if (promptInput) promptInput.focus();
}
$('ktmSummarizeBtn').addEventListener('click',() => {
 const panel = $('ktmSummaryPanel');
 if (panel && !panel.hidden) hideSummaryPanel();
 else openSummaryPanel();
});
$('ktmSumCancel').addEventListener('click',hideSummaryPanel);
$('ktmSumScope').addEventListener('change',refreshSummaryPreview);
$('ktmSumAgent').addEventListener('change',refreshSummaryPreview);
$('ktmSumSend').addEventListener('click',async () => {
 const cfg = roomConfig(activeRoomId);
 const agentId = $('ktmSumAgent') ? $('ktmSumAgent').value : '';
 const scope = $('ktmSumScope') ? $('ktmSumScope').value : 'latest_round';
 const instruction = ($('ktmSumPrompt') ? $('ktmSumPrompt').value : '').trim()
  || t('아래 그룹 대화방에 모인 에이전트별 의견을 공통점·차이점·핵심 결론 순으로 한 번에 정리해 줘.','Summarize the group opinions below.');
 const items = collectGroupSummaryItems(cfg, scope);
 if (!agentId || !items.length) return;
 const MAX_TOTAL = 24000, MAX_EACH = 3500;
 const lines = [];
 let used = 0;
 for (const it of items) {
  const who = isMeSender(it.fromId) ? t('나','Me') : displayName(it.fromId, it.fromAlias);
  const stamp = localHourMinute(it.sent_at) || '';
  const body = text(it.text).trim();
  const clipped = body.length > MAX_EACH ? body.slice(0, MAX_EACH) + '…' : body;
  const entry = '[' + who + (stamp ? ' · ' + stamp : '') + ']\n' + clipped;
  if (used + entry.length > MAX_TOTAL && lines.length) {
   lines.push(t('… (이후 메시지 생략)','… (remaining messages truncated)'));
   break;
  }
  lines.push(entry);
  used += entry.length;
 }
 const header = t('[그룹 의견 정리 요청 · ' + cfg.name + ']', '[Group opinion summary · ' + cfg.name + ']');
 const divider = t('--- 모인 의견 (' + items.length + '건) ---', '--- Collected opinions (' + items.length + ') ---');
 const footer = t('--- 끝 ---', '--- End ---');
 const fullText = header + '\n' + instruction + '\n\n' + divider + '\n' + lines.join('\n\n') + '\n' + footer;
 const btn = $('ktmSumSend'); btn.disabled = true; status('ktmStatus','');
 try {
  const me = mePeer();
  const body = {text: fullText, room_id: cfg.id, to_id: agentId};
  if (me) body.from_id = me.id;
  await api('/api/messages', {method:'POST', body:JSON.stringify(body)});
  hideSummaryPanel();
  pulse({from_id: me ? me.id : 'dashboard', to_id: agentId});
  await refresh(); renderMessenger(true);
 } catch (error) {
  status('ktmStatus', error.message);
 } finally {
  btn.disabled = false;
 }
});
if ($('ktmBookmarksBtn')) {
 $('ktmBookmarksBtn').addEventListener('click', () => {
  const pop = $('ktmBookmarksPopover');
  if (!pop) return;
  closeApprovalsPopover(false);
  const willOpen = pop.hidden;
  if (willOpen) renderBookmarksPopover(activeRoomId);
  pop.hidden = !willOpen;
  $('ktmBookmarksBtn').setAttribute('aria-expanded', String(willOpen));
 });
}
if ($('ktmBookmarksPopClose')) $('ktmBookmarksPopClose').addEventListener('click', () => closeBookmarksPopover(true));
if ($('ktmApprovalsPopClose')) $('ktmApprovalsPopClose').addEventListener('click', () => closeApprovalsPopover(true));
if ($('ktmDensityBtn')) {
 $('ktmDensityBtn').addEventListener('click', () => {
  chatDensity = chatDensity === 'compact' ? 'comfortable' : 'compact';
  try { localStorage.setItem('peers_bridge.chatDensity', chatDensity); } catch {}
  syncDensityBtnUi();
  renderMessengerMain(false, true);
  showToast(chatDensity === 'compact' ? t('컴팩트 밀도로 전환됨', 'Switched to Compact density') : t('여유 밀도로 전환됨', 'Switched to Comfortable density'), 'success');
 });
}
if ($('ktmSoundBtn')) {
 $('ktmSoundBtn').addEventListener('click', () => {
  soundAlertEnabled = !soundAlertEnabled;
  try { localStorage.setItem('peers_bridge.soundAlert', soundAlertEnabled ? '1' : '0'); } catch {}
  syncSoundBtnUi();
  if (soundAlertEnabled) playNotificationChime();
  showToast(soundAlertEnabled ? t('🔔 알림음이 켜졌습니다', '🔔 Sound chime enabled') : t('🔇 알림음이 꺼졌습니다', '🔇 Sound chime muted'), 'success');
 });
}
let slashState = { open: false, start: 0, end: 0, items: [], index: 0 };
let ktmComposing = false;
let ktmMdPreviewOpen = false;
function closeSlashMenu() {
 slashState = { open: false, start: 0, end: 0, items: [], index: 0 };
 const menu = $('ktmSlashMenu');
 if (menu) { menu.hidden = true; menu.replaceChildren(); }
 const input = $('ktmInput');
 if (input && (input.getAttribute('aria-activedescendant') || '').startsWith('ktm-slash-opt-')) {
  input.removeAttribute('aria-activedescendant');
 }
}
function syncKtmInputHeight() {
 const input = $('ktmInput');
 if (!input || !input.style) return '';
 input.style.height = 'auto';
 if (!input.value) {
  input.style.height = '';
  return '';
 }
 const maxH = (typeof isMobileViewport === 'function' && isMobileViewport()) ? 84 : 120;
 const nextH = Math.min(Math.max(input.scrollHeight || 38, 38), maxH) + 'px';
 input.style.height = nextH;
 return nextH;
}
function syncKtmTaskToggleIndicator() {
 const taskBtn = $('ktmTaskToggle'), fmtBtn = $('ktmFmtToggleBtn');
 const active = Boolean(taskBtn && taskBtn.getAttribute('aria-pressed') === 'true');
 if (fmtBtn) {
  if (fmtBtn.classList) fmtBtn.classList.toggle('has-task-active', active);
  const label = active
   ? t('서식·템플릿 도구 (업무 등록 켜짐)', 'Formatting and template tools (task mode on)')
   : t('서식·템플릿 도구', 'Formatting and template tools');
  const tip = active
   ? t('서식·템플릿 도구 (B · 코드 · / · 📌 · 미리보기) (업무 등록 켜짐)', 'Formatting and template tools (B · code · / · 📌 · preview) (task mode on)')
   : t('서식·템플릿 도구 (B · 코드 · / · 📌 · 미리보기)', 'Formatting and template tools (B · code · / · 📌 · preview)');
  fmtBtn.setAttribute('aria-label', label);
  fmtBtn.title = tip;
 }
 return active;
}
function syncKtmComposerMeta() {
 const input = $('ktmInput'), counter = $('ktmCharCounter'), previewBox = $('ktmMarkdownPreview'), previewBody = $('ktmMarkdownPreviewBody');
 if (!input) return;
 syncKtmInputHeight();
 const val = input.value || '';
 if (counter) {
  const show = val.length > 200;
  counter.hidden = !show;
  if (show) {
   const lines = val.split(/\r?\n/).length;
   counter.textContent = t(val.length + '자 · ' + lines + '줄', val.length + ' chars · ' + lines + ' lines');
  }
 }
 if (previewBox && previewBody) {
  previewBox.hidden = !ktmMdPreviewOpen;
  if (ktmMdPreviewOpen) {
   previewBody.replaceChildren();
   if (val.trim()) previewBody.append(renderMentionParagraph(val));
   else previewBody.append(el('p', 'form-note', t('미리볼 내용을 입력해 주세요…', 'Type Markdown to preview…')));
  }
 }
}
function setComposerToolbarOpen(open) {
 const isOpen = Boolean(open);
 const tb = $('ktmComposerToolbar');
 const btn = $('ktmFmtToggleBtn');
 if (tb) tb.hidden = !isOpen;
 if (btn) btn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
 if (!isOpen) {
  ktmMdPreviewOpen = false;
  const previewBtn = $('ktmMdPreviewToggle');
  if (previewBtn) previewBtn.setAttribute('aria-pressed', 'false');
  syncKtmComposerMeta();
  if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 }
 return isOpen;
}
function insertSlashTemplate(tpl) {
 const input = $('ktmInput');
 if (!input || !tpl) return;
 const body = tpl.builtin ? (lang === 'en' ? tpl.bodyEn : tpl.bodyKo) : text(tpl.body);
 const val = input.value;
 const before = val.slice(0, slashState.start);
 const after = val.slice(slashState.end);
 input.value = before + body + after;
 const caret = before.length + body.length;
 input.setSelectionRange(caret, caret);
 closeSlashMenu();
 updateKtmTargetSummary();
 syncKtmComposerMeta();
 if (activeRoomId && activeRoomId !== 'history') {
  ktmDraftRoomId = activeRoomId;
  draftStore.set(activeRoomId, input.value);
 }
 input.focus();
}
function renderSlashTemplateDialog() {
 const list = $('slashTplList');
 if (!list) return;
 list.replaceChildren();
 const all = slashTemplatesStore.listAll();
 for (const tpl of all) {
  const row = el('div', 'slash-tpl-row');
  const info = el('div', 'slash-tpl-info');
  const label = tpl.builtin ? t(tpl.labelKo, tpl.labelEn) : tpl.label;
  const body = tpl.builtin ? t(tpl.bodyKo, tpl.bodyEn) : tpl.body;
  const head = el('div', 'group');
  head.append(el('span', 'ktm-slash-cmd', tpl.command), el('strong', '', label));
  if (tpl.builtin) head.append(el('span', 'badge', t('기본', 'Built-in')));
  info.append(head, el('div', 'slash-tpl-body', body));
  row.append(info);
  if (!tpl.builtin) {
   const del = el('button', 'danger', '×');
   del.type = 'button';
   const delLbl = t('템플릿 ' + tpl.command + ' 삭제', 'Delete template ' + tpl.command);
   del.setAttribute('aria-label', delLbl);
   del.title = delLbl;
   del.addEventListener('click', () => {
    slashTemplatesStore.remove(tpl.id);
    renderSlashTemplateDialog();
   });
   row.append(del);
  }
  list.append(row);
 }
}
function openSlashTemplateDialog() {
 closeSlashMenu();
 const dlg = $('slashTemplateDialog');
 if (!dlg) return;
 status('slashTplError', '');
 renderSlashTemplateDialog();
 if (!dlg.open) dlg.showModal();
 if ($('slashTplCmdInput')) $('slashTplCmdInput').focus();
}
function renderSlashMenu() {
 const menu = $('ktmSlashMenu'), input = $('ktmInput');
 if (!menu) return;
 if (!slashState.open) { closeSlashMenu(); return; }
 closeMentionMenu();
 if (typeof closeKtmComposerToolsPopover === 'function') closeKtmComposerToolsPopover(false);
 menu.replaceChildren();
 if (!slashState.items.length) {
  menu.append(el('p', 'form-note', t('일치하는 템플릿이 없습니다.', 'No matching slash templates.')));
 } else {
  slashState.items.forEach((tpl, idx) => {
   const isActive = idx === slashState.index;
   const btn = el('button', 'ktm-slash-item' + (isActive ? ' active' : ''));
   btn.type = 'button';
   btn.id = 'ktm-slash-opt-' + idx;
   btn.setAttribute('role', 'option');
   btn.setAttribute('aria-selected', String(isActive));
   const label = tpl.builtin ? t(tpl.labelKo, tpl.labelEn) : tpl.label;
   const body = tpl.builtin ? t(tpl.bodyKo, tpl.bodyEn) : tpl.body;
   const meta = el('span', 'ktm-slash-meta');
   meta.append(el('span', 'ktm-slash-label', label), el('span', 'ktm-slash-prev', clipText(body, 64)));
   btn.append(el('span', 'ktm-slash-cmd', tpl.command), meta);
   btn.addEventListener('mousedown', ev => { ev.preventDefault(); insertSlashTemplate(tpl); });
   menu.append(btn);
  });
  if (input && slashState.items[slashState.index]) {
   input.setAttribute('aria-activedescendant', 'ktm-slash-opt-' + slashState.index);
  }
 }
 const manageBtn = el('button', 'ktm-slash-manage-btn', t('+ 템플릿 관리', '+ Manage Templates'));
 manageBtn.type = 'button';
 manageBtn.addEventListener('mousedown', ev => { ev.preventDefault(); openSlashTemplateDialog(); });
 menu.append(manageBtn);
 menu.hidden = false;
}
function syncSlashFromInput(forceOpen = false) {
 const input = $('ktmInput');
 if (!input || ktmComposing || roomConfig(activeRoomId).type === 'history') { closeSlashMenu(); return; }
 const pos = input.selectionStart ?? input.value.length;
 const matched = matchSlashTrigger(input.value, pos);
 if (!matched && !forceOpen) { closeSlashMenu(); return; }
 const all = slashTemplatesStore.listAll();
 const items = filterSlashTemplates(all, matched ? matched.query : '', lang);
 const prevIdx = slashState.open ? Math.min(slashState.index, Math.max(0, items.length - 1)) : 0;
 slashState = {
  open: true,
  start: matched ? matched.start : pos,
  end: matched ? matched.end : pos,
  items,
  index: Math.max(0, prevIdx),
 };
 renderSlashMenu();
}
function closeMentionMenu() {
 mentionState = {open:false,start:0,end:0,items:[],index:0};
 const menu = $('ktmMentionMenu'); if (menu) { menu.hidden = true; menu.replaceChildren(); }
}
function insertMentionItem(item) {
 const input = $('ktmInput'); if (!input || !item) return;
 const val = input.value;
 const replacement = '@' + item.label + ' ';
 input.value = val.slice(0, mentionState.start) + replacement + val.slice(mentionState.end);
 const caret = mentionState.start + replacement.length;
 input.setSelectionRange(caret, caret);
 closeMentionMenu();
 updateKtmTargetSummary();
 syncKtmComposerMeta();
 input.focus();
}
function renderMentionMenu() {
 const menu = $('ktmMentionMenu'); if (!menu) return;
 if (!mentionState.open || !mentionState.items.length) { closeMentionMenu(); return; }
 closeSlashMenu();
 if (typeof closeKtmComposerToolsPopover === 'function') closeKtmComposerToolsPopover(false);
 menu.replaceChildren();
 mentionState.items.forEach((item, idx) => {
  const btn = el('button','ktm-mention-item' + (idx === mentionState.index ? ' active' : '') + (!item.isAll && !item.isOnline ? ' offline' : ''));
  btn.type = 'button'; btn.setAttribute('role','option'); btn.setAttribute('aria-selected',String(idx === mentionState.index));
  const av = el('span','ktm-mention-av',item.isAll ? '📢' : peerInitials(item.label));
  if (item.isAll) { av.style.background = '#fee500'; av.style.color = '#191919'; }
  else if (item.color) { av.style.background = item.color; av.style.color = contrastTextForHex(item.color); }
  btn.append(av,el('span','ktm-mention-name','@' + item.label));
  if (item.sub) btn.append(el('span','ktm-mention-sub',item.sub));
  if (!item.isAll) btn.append(el('span',item.isOnline ? 'badge ok' : 'badge off',item.isOnline ? 'ON' : 'OFF'));
  btn.addEventListener('mousedown',event => { event.preventDefault(); insertMentionItem(item); });
  menu.append(btn);
 });
 menu.hidden = false;
}
function syncMentionFromInput() {
 const input = $('ktmInput'), cfg = roomConfig(activeRoomId);
 updateKtmTargetSummary(cfg);
 if (!input || (cfg.type !== 'all' && cfg.type !== 'group' && cfg.type !== 'peer_pair')) { closeMentionMenu(); return; }
 const pos = input.selectionStart ?? input.value.length;
 const before = input.value.slice(0, pos);
 const match = /(^|\s)(@[^\s@]*)$/.exec(before);
 if (!match) { closeMentionMenu(); return; }
 const token = match[2], query = token.slice(1), start = pos - token.length;
 const items = mentionCandidatesForRoom(cfg, query);
 if (!items.length) { closeMentionMenu(); return; }
 const prevIdx = mentionState.open ? Math.min(mentionState.index, items.length - 1) : 0;
 mentionState = {open:true,start,end:pos,items,index:Math.max(0, prevIdx)};
 renderMentionMenu();
}
$('ktmInput').addEventListener('compositionstart', () => { ktmComposing = true; closeSlashMenu(); });
$('ktmInput').addEventListener('compositionend', () => { ktmComposing = false; syncSlashFromInput(false); });
$('ktmInput').addEventListener('input', event => {
 syncMentionFromInput();
 if (!mentionState.open && !(event && event.isComposing) && !ktmComposing) syncSlashFromInput(false);
 else if (mentionState.open) closeSlashMenu();
 syncKtmComposerMeta();
 const roomId = activeRoomId;
 if (roomId && roomId !== 'history') {
  ktmDraftRoomId = roomId;
  const presenceChanged = draftStore.set(roomId, $('ktmInput').value);
  if (presenceChanged) renderMessengerSidebar();
 }
});
$('ktmInput').addEventListener('click', () => {
 syncMentionFromInput();
 if (!mentionState.open) syncSlashFromInput(false);
});
$('ktmInput').addEventListener('blur', () => setTimeout(() => { closeMentionMenu(); closeSlashMenu(); }, 130));
$('ktmInput').addEventListener('keydown', event => {
 if (mentionState.open && mentionState.items.length) {
  if (event.key === 'ArrowDown') { event.preventDefault(); mentionState.index = (mentionState.index + 1) % mentionState.items.length; renderMentionMenu(); return; }
  if (event.key === 'ArrowUp') { event.preventDefault(); mentionState.index = (mentionState.index + mentionState.items.length - 1) % mentionState.items.length; renderMentionMenu(); return; }
  if ((event.key === 'Enter' || event.key === 'Tab') && !event.isComposing) { event.preventDefault(); insertMentionItem(mentionState.items[mentionState.index]); return; }
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeMentionMenu(); return; }
 }
 if (slashState.open) {
  if (event.key === 'ArrowDown' && slashState.items.length) { event.preventDefault(); slashState.index = (slashState.index + 1) % slashState.items.length; renderSlashMenu(); return; }
  if (event.key === 'ArrowUp' && slashState.items.length) { event.preventDefault(); slashState.index = (slashState.index + slashState.items.length - 1) % slashState.items.length; renderSlashMenu(); return; }
  if (event.key === 'Enter' && !event.isComposing && slashState.items[slashState.index]) { event.preventDefault(); insertSlashTemplate(slashState.items[slashState.index]); return; }
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeSlashMenu(); return; }
 }
 if (event.key === 'Tab' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing) {
  const ktmBookmarksPopover = $('ktmBookmarksPopover'), ktmApprovalsPopover = $('ktmApprovalsPopover'), ktmThreadDrawer = $('ktmThreadDrawer');
  const input = $('ktmInput');
  const pos = input.selectionStart ?? 0;
  if (!slashState.open && !mentionState.open && !(ktmBookmarksPopover && !ktmBookmarksPopover.hidden) && !(ktmApprovalsPopover && !ktmApprovalsPopover.hidden) && !(ktmThreadDrawer && !ktmThreadDrawer.hidden) && isCaretInsideUnclosedCodeFence(input.value, pos)) {
   event.preventDefault();
   const end = input.selectionEnd ?? pos;
   input.value = input.value.slice(0, pos) + '  ' + input.value.slice(end);
   input.setSelectionRange(pos + 2, pos + 2);
   syncKtmComposerMeta();
   return;
  }
 }
 if (event.key === 'Escape' && ktmReplyTo) { event.preventDefault(); event.stopPropagation(); clearKtmReply(); return; }
 if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('ktmForm').requestSubmit(); }
});
function applyKtmToolbarFormat(kind) {
 const input = $('ktmInput');
 if (!input) return;
 const next = applyComposerFormat(input.value, input.selectionStart ?? input.value.length, input.selectionEnd ?? input.value.length, kind);
 input.value = next.value;
 input.focus();
 input.setSelectionRange(next.selectionStart, next.selectionEnd);
 updateKtmTargetSummary();
 syncKtmComposerMeta();
 if (activeRoomId && activeRoomId !== 'history') {
  ktmDraftRoomId = activeRoomId;
  draftStore.set(activeRoomId, input.value);
 }
}
if ($('ktmFmtBoldBtn')) $('ktmFmtBoldBtn').addEventListener('click', () => applyKtmToolbarFormat('bold'));
if ($('ktmFmtCodeBtn')) $('ktmFmtCodeBtn').addEventListener('click', () => applyKtmToolbarFormat('code'));
if ($('ktmFmtCodeBlockBtn')) $('ktmFmtCodeBlockBtn').addEventListener('click', () => applyKtmToolbarFormat('codeblock'));
if ($('ktmFmtBulletBtn')) $('ktmFmtBulletBtn').addEventListener('click', () => applyKtmToolbarFormat('bullet'));
if ($('ktmSlashTriggerBtn')) {
 $('ktmSlashTriggerBtn').addEventListener('click', () => {
  if (slashState.open) closeSlashMenu();
  else {
   if ($('ktmInput')) $('ktmInput').focus();
   syncSlashFromInput(true);
  }
 });
}
if ($('ktmMdPreviewToggle')) {
 $('ktmMdPreviewToggle').addEventListener('click', () => {
  ktmMdPreviewOpen = !ktmMdPreviewOpen;
  $('ktmMdPreviewToggle').setAttribute('aria-pressed', String(ktmMdPreviewOpen));
  syncKtmComposerMeta();
  if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 });
}
if ($('ktmFmtToggleBtn')) {
 $('ktmFmtToggleBtn').addEventListener('click', () => {
  const tb = $('ktmComposerToolbar');
  setComposerToolbarOpen(Boolean(tb && tb.hidden));
 });
}
if ($('ktmComposerToolbar')) {
 $('ktmComposerToolbar').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('ktmComposerToolbar').hidden) {
   event.preventDefault();
   event.stopPropagation();
   setComposerToolbarOpen(false);
   if ($('ktmFmtToggleBtn') && typeof $('ktmFmtToggleBtn').focus === 'function') {
    $('ktmFmtToggleBtn').focus();
   }
  }
 });
}
if ($('slashTplCloseX')) $('slashTplCloseX').addEventListener('click', () => $('slashTemplateDialog').close());
if ($('slashTplCloseBtn')) $('slashTplCloseBtn').addEventListener('click', () => $('slashTemplateDialog').close());
if ($('slashTplForm')) {
 $('slashTplForm').addEventListener('submit', ev => {
  ev.preventDefault();
  status('slashTplError', '');
  const added = slashTemplatesStore.add($('slashTplCmdInput').value, $('slashTplLabelInput').value, $('slashTplBodyInput').value);
  if (!added) {
   status('slashTplError', t('올바른 /명령어와 내용을 입력해 주세요 (중복 불가).', 'Enter a valid unique /command and prompt body.'));
   return;
  }
  $('slashTplCmdInput').value = '';
  $('slashTplLabelInput').value = '';
  $('slashTplBodyInput').value = '';
  renderSlashTemplateDialog();
  showToast(t('템플릿 ' + added.command + ' 추가됨', 'Added template ' + added.command), 'success');
 });
}
function closeKtmComposerToolsPopover(restoreFocus = false) {
 const pop = $('ktmComposerToolsPopover');
 const btn = $('ktmComposerToolsBtn');
 if (pop) pop.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus && typeof btn.focus === 'function') btn.focus();
 }
}
function syncKtmComposerToolsPopover() {
 const taskBtn = $('ktmTaskToggle');
 const previewBtn = $('ktmMdPreviewToggle');
 const autoReadBtn = $('ktmAutoReadBtn');
 const soundBtn = $('ktmSoundBtn');
 const taskOn = Boolean(taskBtn && taskBtn.getAttribute('aria-pressed') === 'true');
 const previewOn = Boolean((typeof ktmMdPreviewOpen !== 'undefined' && ktmMdPreviewOpen) || (previewBtn && previewBtn.getAttribute('aria-pressed') === 'true'));
 const autoReadOn = Boolean((typeof autoReadTtsEnabled !== 'undefined' && autoReadTtsEnabled) || (autoReadBtn && autoReadBtn.getAttribute('aria-pressed') === 'true'));
 const soundOn = Boolean((typeof soundAlertEnabled !== 'undefined' && soundAlertEnabled) || (soundBtn && soundBtn.getAttribute('aria-pressed') === 'true'));
 const setSwitch = (id, on) => {
  const sw = $(id);
  if (sw) sw.setAttribute('aria-checked', String(Boolean(on)));
 };
 setSwitch('ktmToolSwitchTask', taskOn);
 setSwitch('ktmToolSwitchPreview', previewOn);
 setSwitch('ktmToolSwitchAutoRead', autoReadOn);
 setSwitch('ktmToolSwitchSound', soundOn);
 const activeCount = (taskOn ? 1 : 0) + (previewOn ? 1 : 0) + (autoReadOn ? 1 : 0) + (soundOn ? 1 : 0);
 const cntEl = $('ktmToolsActiveCount');
 if (cntEl) cntEl.textContent = t(activeCount + '개 활성', activeCount + ' active');
 const badge = $('ktmComposerToolsBadge');
 if (badge) {
  badge.hidden = activeCount === 0;
  badge.textContent = activeCount > 0 ? String(activeCount) : '';
 }
 const toolsBtn = $('ktmComposerToolsBtn');
 if (toolsBtn && toolsBtn.classList) toolsBtn.classList.toggle('has-active', activeCount > 0);
 return activeCount;
}
function setKtmComposerToolsPopoverOpen(open, restoreFocus = false) {
 const isOpen = Boolean(open);
 const pop = $('ktmComposerToolsPopover');
 const btn = $('ktmComposerToolsBtn');
 if (!isOpen) {
  closeKtmComposerToolsPopover(restoreFocus);
  return false;
 }
 if (typeof closeSlashMenu === 'function') closeSlashMenu();
 if (typeof closeMentionMenu === 'function') closeMentionMenu();
 syncKtmComposerToolsPopover();
 if (pop) pop.hidden = false;
 if (btn) btn.setAttribute('aria-expanded', 'true');
 return true;
}
if ($('ktmComposerToolsBtn')) {
 $('ktmComposerToolsBtn').addEventListener('click', () => {
  const pop = $('ktmComposerToolsPopover');
  setKtmComposerToolsPopoverOpen(Boolean(pop && pop.hidden), false);
 });
}
if ($('ktmComposerToolsPopover')) {
 $('ktmComposerToolsPopover').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('ktmComposerToolsPopover').hidden) {
   event.preventDefault();
   event.stopPropagation();
   closeKtmComposerToolsPopover(true);
  }
 });
}
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
 document.addEventListener('click', event => {
  const pop = $('ktmComposerToolsPopover');
  if (!pop || pop.hidden) return;
  const btn = $('ktmComposerToolsBtn');
  const tgt = event && event.target;
  if (tgt && ((typeof pop.contains === 'function' && pop.contains(tgt)) || (btn && typeof btn.contains === 'function' && btn.contains(tgt)))) return;
  closeKtmComposerToolsPopover(false);
 });
}
if ($('ktmComposerSlashQuickBtn')) {
 $('ktmComposerSlashQuickBtn').addEventListener('click', () => {
  closeKtmComposerToolsPopover(false);
  if (slashState.open) closeSlashMenu();
  else {
   if ($('ktmInput') && typeof $('ktmInput').focus === 'function') $('ktmInput').focus();
   syncSlashFromInput(true);
  }
 });
}
if ($('ktmToolSwitchTask')) {
 $('ktmToolSwitchTask').addEventListener('click', () => {
  const taskBtn = $('ktmTaskToggle');
  if (taskBtn) {
   const next = taskBtn.getAttribute('aria-pressed') !== 'true';
   taskBtn.setAttribute('aria-pressed', String(next));
   if (typeof syncKtmTaskToggleIndicator === 'function') syncKtmTaskToggleIndicator();
  }
  syncKtmComposerToolsPopover();
 });
}
if ($('ktmToolSwitchPreview')) {
 $('ktmToolSwitchPreview').addEventListener('click', () => {
  ktmMdPreviewOpen = !ktmMdPreviewOpen;
  if ($('ktmMdPreviewToggle')) $('ktmMdPreviewToggle').setAttribute('aria-pressed', String(ktmMdPreviewOpen));
  if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
  syncKtmComposerToolsPopover();
 });
}
if ($('ktmToolSwitchAutoRead')) {
 $('ktmToolSwitchAutoRead').addEventListener('click', () => {
  const btn = $('ktmAutoReadBtn');
  if (btn && typeof btn.click === 'function') {
   btn.click();
  } else {
   const next = !(typeof autoReadTtsEnabled !== 'undefined' && autoReadTtsEnabled);
   if (typeof saveAutoReadTtsPref === 'function') saveAutoReadTtsPref(next);
  }
  syncKtmComposerToolsPopover();
 });
}
if ($('ktmToolSwitchSound')) {
 $('ktmToolSwitchSound').addEventListener('click', () => {
  const btn = $('ktmSoundBtn');
  if (btn && typeof btn.click === 'function') {
   btn.click();
  } else if (typeof soundAlertEnabled !== 'undefined') {
   soundAlertEnabled = !soundAlertEnabled;
   if (typeof syncSoundBtnUi === 'function') syncSoundBtnUi();
  }
  syncKtmComposerToolsPopover();
 });
}
async function dispatchOptimisticMessage(entry) {
 if (!entry) return;
 try {
  const attIds = Array.isArray(entry.files) && entry.files.length ? await uploadFiles(entry.files, 'ktmStatus') : [];
  const me = mePeer();
  const body = { text: entry.text, room_id: entry.roomId };
  if (me) body.from_id = me.id;
  if (entry.replyToId != null && Number.isInteger(entry.replyToId)) body.reply_to_id = entry.replyToId;
  if (entry.createTask) body.create_task = true;
  if (attIds.length) body.attachments = attIds;
  if (entry.sendTargets.length === 1) body.to_id = entry.sendTargets[0];
  else if (entry.sendTargets.length > 1) body.to_ids = entry.sendTargets;
  await api('/api/messages', { method: 'POST', body: JSON.stringify(body) });
  optimisticRemove(optimisticMessages, entry.roomId, entry.clientId);
  status('ktmStatus', '');
  if (entry.roomId && roomDeliveryFailState.has(entry.roomId)) {
   const sentTargetPeer = entry.sendTargets.length === 1 ? peers().find(p => p.id === entry.sendTargets[0]) : null;
   if (!sentTargetPeer || !peerDegraded(sentTargetPeer)) roomDeliveryFailState.delete(entry.roomId);
  }
  const fromId = me ? me.id : 'dashboard';
  for (const tid of entry.sendTargets) pulse({ from_id: fromId, to_id: tid });
  await refresh();
  renderMessenger(true);
 } catch (error) {
  const errMsg = error && error.message ? error.message : t('메시지 전송 실패', 'Failed to send message');
  const isOfflineErr = (typeof navigator !== 'undefined' && navigator.onLine === false) || (error instanceof TypeError);
  if (isOfflineErr && typeof offlineOutboxStore !== 'undefined' && offlineOutboxStore && !entry.files.length && entry.text) {
   offlineOutboxStore.enqueue({ id: entry.clientId, roomId: entry.roomId, text: entry.text, sendTargets: entry.sendTargets, replyToId: entry.replyToId, createTask: entry.createTask });
   optimisticRemove(optimisticMessages, entry.roomId, entry.clientId);
   if (typeof renderKtmOutboxBar === 'function') renderKtmOutboxBar();
   showToast(t('📡 오프라인 상태 — 발신 대기열에 저장했습니다', '📡 Offline — queued in outbox'), 'warn');
   renderMessenger(false);
   return;
  }
  optimisticMarkFailed(optimisticMessages, entry.roomId, entry.clientId, errMsg);
  if (entry.roomId) {
   const failTargetId = entry.sendTargets.length === 1 ? entry.sendTargets[0] : '';
   recordRoomDeliveryFailure(entry.roomId, errMsg, failTargetId);
  }
  status('ktmStatus', errMsg);
  renderMessenger(false);
 }
}
function retryOptimisticMessage(roomId, clientId) {
 const updated = optimisticMarkSending(optimisticMessages, roomId, clientId);
 if (!updated) return;
 status('ktmStatus', '');
 renderMessenger(false);
 void dispatchOptimisticMessage(updated);
}
function discardOptimisticMessage(roomId, clientId) {
 if (optimisticRemove(optimisticMessages, roomId, clientId)) {
  status('ktmStatus', '');
  renderMessenger(false);
 }
}
$('ktmForm').addEventListener('submit',async event => {
 event.preventDefault();
 closeMentionMenu();
 closeSlashMenu();
 const cfg = roomConfig(activeRoomId), input = $('ktmInput'), textVal = input.value.trim();
 if (!textVal && !ktmPendingFiles.length) return;
 const resolved = resolveEffectiveTargets(textVal, cfg), sendTargets = resolved.targets;
 const objectNoteOnly = cfg && cfg.type === 'object_thread' && !sendTargets.length;
 if (!sendTargets.length && !objectNoteOnly) { status('ktmStatus',t('전송할 대상 봇이 없습니다.','No target bots available.')); return; }
 status('ktmStatus','');
 const replyToId = ktmReplyTo && Number.isInteger(ktmReplyTo.id) ? ktmReplyTo.id : null;
 const createTask = Boolean($('ktmTaskToggle') && $('ktmTaskToggle').getAttribute('aria-pressed') === 'true');
 const filesSnapshot = ktmPendingFiles.slice();
 const entry = optimisticAdd(optimisticMessages, {
  clientId: 'opt-' + Date.now() + '-' + (++optimisticSeq),
  roomId: cfg.id,
  text: textVal,
  replyToId,
  createTask,
  sendTargets: sendTargets.slice(),
  files: filesSnapshot,
  status: 'sending',
  error: '',
 });
 clearRoomUnreadDivider(cfg.id);
 input.value = '';
 syncKtmComposerMeta();
 draftStore.remove(cfg.id);
 ktmPendingFiles = [];
 renderKtmFiles();
 clearKtmReply();
 if ($('ktmTaskToggle')) $('ktmTaskToggle').setAttribute('aria-pressed','false');
 syncKtmTaskToggleIndicator();
 if (typeof closeKtmComposerToolsPopover === 'function') closeKtmComposerToolsPopover(false);
 if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 updateKtmTargetSummary(cfg);
 renderMessenger(true);
 input.focus();
 void dispatchOptimisticMessage(entry);
});
function refreshTopologyActivityInPlace() {
 const root = $('topology'); if (!root) return;
 let stateChanged = false;
 const byId = new Map(peers().map(p => [p.id, p]));
 for (const node of root.querySelectorAll('g.peer-node[data-peer]')) {
  const peer = byId.get(node.dataset.peer);
  if (!peer) continue;
  const act = peerActivity(peer);
  if ((node.dataset.actState || 'idle') !== act.state) { stateChanged = true; break; }
  if (act.state === 'working' || act.state === 'waiting') {
   const subEl = node.querySelector('text[data-act-sub]');
   if (subEl) subEl.textContent = clipText(act.detail + (act.since ? ' · ' + formatElapsed(act.since) : ''), 20);
  }
 }
 if (stateChanged) renderTopology();
}
setInterval(() => {
 if (!displayed || paused) return;
 const hasActive = peers().some(p => { const s = peerActivity(p).state; return s === 'working' || s === 'waiting'; });
 const hasTypingDom = !!($('ktmLog') && $('ktmLog').querySelector('.kt-typing-row'));
 const hasWorkBar = !!($('ktmWorkBar') && !$('ktmWorkBar').hidden);
 if (hasActive || hasTypingDom || hasWorkBar || Number($('workingCount').textContent) > 0) { updateWorkingLight(); refreshTopologyActivityInPlace(); refreshOpenHostPopover(); renderMessengerIfOpen(); if ($('messengerDialog') && $('messengerDialog').open) renderMessengerWorkBar(roomConfig(activeRoomId)); }
},5000);
