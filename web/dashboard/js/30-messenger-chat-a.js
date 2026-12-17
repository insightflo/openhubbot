// --- Unified KakaoTalk Command Messenger (개별 / 선택 초대 그룹 / 전체 대화방) ---
function loadCustomRooms() {
 try {
  const parsed = JSON.parse(localStorage.getItem('peers_bridge.chatRooms') || '[]');
  if (!Array.isArray(parsed)) return [];
  return parsed.filter(r => r && typeof r.id === 'string' && Array.isArray(r.members)).map(r => ({id:text(r.id),name:text(r.name),members:r.members.map(text).filter(Boolean),bot_relay:Boolean(r.bot_relay)}));
 } catch { return []; }
}
function saveCustomRooms() {
 try { localStorage.setItem('peers_bridge.chatRooms',JSON.stringify(customRooms)); } catch {}
}
let customRooms = loadCustomRooms();
let roomsMigratedToServer = false;
function syncServerRooms(serverRooms) {
 if (!Array.isArray(serverRooms)) return;
 // One-time migration: promote any legacy browser-only localStorage rooms to the hub SQLite DB.
 if (!roomsMigratedToServer) {
  roomsMigratedToServer = true;
  let alreadyMigrated = false;
  try { alreadyMigrated = localStorage.getItem('peers_bridge.chatRoomsMigrated') === '1'; } catch {}
  if (!alreadyMigrated) {
   const serverIds = new Set(serverRooms.map(r => r.id));
   const localOnly = loadCustomRooms().filter(r => r.id.startsWith('grp:') && r.members.length && !serverIds.has(r.id));
   try { localStorage.setItem('peers_bridge.chatRoomsMigrated', '1'); } catch {}
   if (localOnly.length) {
    Promise.allSettled(localOnly.map(r => api('/api/rooms',{method:'POST',body:JSON.stringify({id:r.id,name:r.name,members:r.members,bot_relay:Boolean(r.bot_relay)})}))).catch(() => {});
   }
  }
 }
 customRooms = serverRooms.map(r => ({id:text(r.id),name:text(r.name),members:r.members.map(text).filter(Boolean),bot_relay:Boolean(r.bot_relay)}));
 saveCustomRooms();
}
let activeRoomId = 'all', allRoomScope = 'online', editingGroupId = null, ktmPendingFiles = [];
let ktmWorkExpanded = false, ktmWorkRoomId = '';
function formatWorkMmSs(sinceMs) {
 if (!Number.isFinite(sinceMs) || sinceMs <= 0) return '';
 const sec = Math.max(0, Math.floor((Date.now() - sinceMs) / 1000));
 const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
 const mm = String(m).padStart(2, '0'), ss = String(s).padStart(2, '0');
 return h > 0 ? (h + ':' + mm + ':' + ss) : (mm + ':' + ss);
}
function activeWorkForRoom(cfg) {
 if (!cfg || cfg.type === 'history') return [];
 const allPeers = peers(), byId = new Map(allPeers.map(p => [p.id, p]));
 const items = [], seenHostAgents = new Set(), hostIds = new Set(), memberAgentKeys = new Set();
 for (const memberId of cfg.members) {
  const peer = byId.get(memberId) || (text(memberId) === 'hubbot' ? peerOrHubBotById(memberId) : null);
  if (!peer || !online(peer) || isHuman(peer) || isMuted(peer)) continue;
  const hid = text(peer.host_id).trim();
  const aid = text(peer.agent_id).trim();
  if (hid) {
   hostIds.add(hid);
   if (aid) memberAgentKeys.add(hid + ':id:' + aid.toLowerCase());
  }
  if (isHost(peer)) hostIds.add(peer.id);
  const act = peerActivity(peer);
  if (act.state === 'working' || act.state === 'waiting') {
   const label = peerLabel(peer);
   items.push({
    key: 'peer:' + peer.id,
    id: peer.id,
    name: label,
    state: act.state,
    detail: text(act.detail).trim() || (act.state === 'waiting' ? t('승인/입력 대기 중…','Awaiting approval…') : t('진행 중인 작업 처리 중…','Processing active task…')),
    since: act.since || 0,
    isSubAgent: false,
    hostLabel: '',
   });
   if (hid) {
    if (aid) seenHostAgents.add(hid + ':id:' + aid.toLowerCase());
    if (label) seenHostAgents.add(hid + ':name:' + label.trim().toLowerCase());
   }
  } else if (act.presence_reason) {
   items.push({
    key: 'peer:' + peer.id,
    id: peer.id,
    name: peerLabel(peer),
    state: 'idle',
    detail: text(act.detail).trim() || presenceReasonLabel(act.presence_reason),
    since: 0,
    isSubAgent: false,
    hostLabel: '',
    presence_reason: act.presence_reason,
    presence: true,
   });
  }
 }
 for (const hid of hostIds) {
  const host = byId.get(hid);
  if (!host || !online(host) || !isHost(host) || isMuted(host)) continue;
  const hostAgents = Array.isArray(host.agents) ? host.agents : [];
  for (const agent of hostAgents) {
   if (!agent) continue;
   const st = text(agent.activity).trim().toLowerCase();
   if (st !== 'working' && st !== 'waiting') continue;
   const aid = text(agent.id).trim();
   const aname = text(agent.name).trim() || aid;
   if (!aid && !aname) continue;
   const idKey = aid ? (hid + ':id:' + aid.toLowerCase()) : '';
   const nameKey = aname ? (hid + ':name:' + aname.toLowerCase()) : '';
   if ((idKey && seenHostAgents.has(idKey)) || (nameKey && seenHostAgents.has(nameKey))) continue;
   if (idKey) seenHostAgents.add(idKey);
   if (nameKey) seenHostAgents.add(nameKey);
   const isSub = !(idKey && memberAgentKeys.has(idKey));
   items.push({
    key: 'agent:' + hid + ':' + (aid || aname),
    id: aid || aname,
    name: aname,
    state: st,
    detail: text(agent.activity_detail).trim() || (st === 'waiting' ? t('승인/입력 대기 중…','Awaiting approval…') : t('진행 중인 작업 처리 중…','Processing active task…')),
    since: Date.parse(agent.activity_updated_at) || 0,
    isSubAgent: isSub,
    hostLabel: peerLabel(host),
   });
  }
 }
 items.sort((a, b) => {
  const weight = item => item.state === 'waiting' ? 0 : (item.presence_reason ? 1 : 2);
  const wa = weight(a), wb = weight(b);
  if (wa !== wb) return wa - wb;
  const sa = a.isSubAgent ? 1 : 0, sb = b.isSubAgent ? 1 : 0;
  if (sa !== sb) return sa - sb;
  return (a.since || Infinity) - (b.since || Infinity);
 });
 return items;
}
function workingBotsForRoom(cfg, raw) {
 if (!cfg || cfg.type === 'history') return [];
 const allPeers = peers(), byId = new Map(allPeers.map(p => [p.id, p]));
 const out = [], seen = new Set();
 for (const memberId of cfg.members) {
  const p = byId.get(memberId) || (text(memberId) === 'hubbot' ? peerOrHubBotById(memberId) : null);
  if (!p || !online(p) || isHuman(p) || isMuted(p)) continue;
  const act = peerActivity(p);
  if (act.state === 'working' || act.state === 'waiting') {
   if (!seen.has(p.id)) { seen.add(p.id); out.push(p); }
  }
 }
 if (Array.isArray(raw)) {
  for (const tp of roomTypingPeers(cfg, raw)) {
   if ((tp.phase === 'working' || tp.phase === 'waiting') && tp.bot && !seen.has(tp.id)) {
    seen.add(tp.id);
    out.push(tp.bot);
   }
  }
 }
 return out;
}
function pendingOutgoingMessagesForRoom(cfg, raw) {
 if (!cfg || cfg.type === 'history' || cfg.type === 'peer_pair' || cfg.id === 'history' || String(cfg.id || '').startsWith('peer:')) return [];
 const msgs = Array.isArray(raw) ? raw : [];
 return msgs.filter(m => m && isMeSender(linkEndpointId(m.from_id)) && !delivered(m) && Number.isInteger(Number(m.id)) && Number(m.id) > 0);
}
function purgeMessageIdFromLocalState(messageId) {
 const idNum = Number(messageId);
 if (!Number.isFinite(idNum) || idNum <= 0) return;
 for (const [k, list] of roomHistoryCache.entries()) {
  if (Array.isArray(list) && list.some(m => m && Number(m.id) === idNum)) {
   roomHistoryCache.set(k, list.filter(m => !m || Number(m.id) !== idNum));
  }
 }
 if (displayed && Array.isArray(displayed.recent_messages)) {
  displayed = {...displayed, recent_messages: displayed.recent_messages.filter(m => !m || Number(m.id) !== idNum)};
 }
 if (latest && Array.isArray(latest.recent_messages)) {
  latest = {...latest, recent_messages: latest.recent_messages.filter(m => !m || Number(m.id) !== idNum)};
 }
}
function settleMessageDeliveredInLocalState(messageId) {
 const idNum = Number(messageId);
 if (!Number.isFinite(idNum) || idNum <= 0) return;
 const markDeliveredRow = m => (m && Number(m.id) === idNum && !delivered(m)) ? {...m, delivered: 1} : m;
 for (const [k, list] of roomHistoryCache.entries()) {
  if (Array.isArray(list) && list.some(m => m && Number(m.id) === idNum && !delivered(m))) {
   roomHistoryCache.set(k, list.map(markDeliveredRow));
  }
 }
 if (displayed && Array.isArray(displayed.recent_messages)) {
  displayed = {...displayed, recent_messages: displayed.recent_messages.map(markDeliveredRow)};
 }
 if (latest && Array.isArray(latest.recent_messages)) {
  latest = {...latest, recent_messages: latest.recent_messages.map(markDeliveredRow)};
 }
}
async function cancelQueuedMessage(messageId, btnEl) {
 if (btnEl) btnEl.disabled = true;
 try {
  await api('/api/messages/' + encodeURIComponent(String(messageId)), { method: 'DELETE' });
  purgeMessageIdFromLocalState(messageId);
  showToast(t('대기 중인 전송을 취소했습니다.', 'Cancelled queued message.'), 'success');
  renderMessenger(false);
  await refresh();
 } catch (error) {
  if (error && error.status === 409) {
   settleMessageDeliveredInLocalState(messageId);
   renderFlow(); renderSelectedMessages(); renderMessengerIfOpen();
   const msg = t('이미 전달된 메시지입니다.', 'Message was already delivered.');
   showToast(msg, 'warn');
   status('ktmStatus', msg, 'error');
   await refresh();
  } else if (error && error.status === 404) {
   purgeMessageIdFromLocalState(messageId);
   renderFlow(); renderSelectedMessages(); renderMessengerIfOpen();
   const goneMsg = t('이미 삭제된 메시지입니다.', 'Message was already removed.');
   showToast(goneMsg, 'warn');
   status('ktmStatus', goneMsg, 'error');
  } else {
   const errMsg = (error && error.message) ? error.message : t('전송 취소 실패', 'Failed to cancel queued message');
   showToast(errMsg, 'warn');
   status('ktmStatus', errMsg, 'error');
  }
 } finally {
  if (btnEl) btnEl.disabled = false;
 }
}
async function cancelAllQueuedMessagesForRoom(pendingMessages, btnEl) {
 const list = Array.isArray(pendingMessages) ? pendingMessages.filter(m => m && m.id != null) : [];
 if (!list.length) return;
 if (btnEl) btnEl.disabled = true;
 let okCount = 0;
 let conflictCount = 0;
 let failMsg = '';
 try {
  const results = await Promise.allSettled(
   list.map(m => api('/api/messages/' + encodeURIComponent(String(m.id)), { method: 'DELETE' }).then(() => m.id))
  );
  results.forEach((res, idx) => {
   if (res.status === 'fulfilled') {
    okCount += 1;
    purgeMessageIdFromLocalState(res.value);
   } else if (res.reason && res.reason.status === 409) {
    conflictCount += 1;
    settleMessageDeliveredInLocalState(list[idx] && list[idx].id);
   } else if (!failMsg && res.reason) {
    failMsg = res.reason.message || String(res.reason);
   }
  });
  if (okCount > 0) {
   showToast(t('대기 중인 메시지 ' + okCount + '건을 모두 삭제했습니다.', 'Cleared ' + okCount + ' queued messages.'), 'success');
   status('ktmStatus', '');
  } else if (conflictCount > 0) {
   const msg = t('이미 전달된 메시지입니다.', 'Messages were already delivered.');
   showToast(msg, 'warn');
   status('ktmStatus', msg, 'error');
  } else if (failMsg) {
   showToast(failMsg, 'warn');
   status('ktmStatus', failMsg, 'error');
  }
  renderMessenger(false);
  await refresh();
 } finally {
  if (btnEl) btnEl.disabled = false;
 }
}
async function interruptWorkingBotsInActiveRoom() {
 const cfg = roomConfig(activeRoomId);
 if (!cfg || cfg.type === 'history') return;
 const roomIdx = buildRoomIndex(messengerMessagePool(cfg.id));
 const raw = roomRawMessages(cfg, roomIdx);
 const targets = workingBotsForRoom(cfg, raw);
 if (!targets.length) return;
 const btn = $('ktmStopBtn');
 if (btn) btn.disabled = true;
 try {
  const results = await Promise.allSettled(
   targets.map(bot => api('/api/peers/' + encodeURIComponent(bot.id) + '/interrupt', {
    method: 'POST',
    body: JSON.stringify({ room_id: cfg.id, reason: 'user_stop' }),
   }))
  );
  const okCount = results.filter(r => r.status === 'fulfilled').length;
  if (okCount > 0) {
   const msg = t('⏹ 작업 중단 요청됨', '⏹ Stop requested');
   showToast(msg, 'success');
   status('ktmStatus', msg, 'success');
   await refresh();
  } else {
   const firstErr = results.find(r => r.status === 'rejected');
   const errMsg = firstErr && firstErr.reason ? firstErr.reason.message : t('중단 요청 실패', 'Failed to stop');
   showToast(errMsg, 'warn');
   status('ktmStatus', errMsg, 'error');
  }
 } finally {
  if (btn) btn.disabled = false;
 }
}
function renderMessengerTypingBar(cfg, raw) {
 const bar = $('ktmTypingBar'), textEl = $('ktmTypingBarText'), stopBtn = $('ktmStopBtn');
 if (!bar || !textEl) return;
 // Unified bottom #ktmWorkBar already displays active work + Stop button; never duplicate.
 const workBarVisible = !!($('ktmWorkBar') && !$('ktmWorkBar').hidden);
 const working = workingBotsForRoom(cfg, raw);
 if (stopBtn) {
  setKubBtnLabel(stopBtn, t('중단', 'Stop'));
  stopBtn.title = t('현재 작업 중단 요청', 'Stop working bots');
  stopBtn.hidden = !working.length;
 }
 if (!working.length || workBarVisible) {
  bar.hidden = true;
  bar.classList.remove('waiting');
  return;
 }
 const first = working[0];
 const firstAct = peerActivity(first);
 const isWait = firstAct.state === 'waiting';
 const label = working.length === 1
  ? (isWait ? t(peerLabel(first) + ' 승인 대기 중…', peerLabel(first) + ' awaiting approval…') : t(peerLabel(first) + ' 작업 중…', peerLabel(first) + ' working…'))
  : t(peerLabel(first) + ' 외 ' + (working.length - 1) + '명 작업 중…', peerLabel(first) + ' +' + (working.length - 1) + ' working…');
 bar.hidden = false;
 bar.classList.toggle('waiting', isWait);
 setTextIfChanged(textEl, label);
}
function renderMessengerQueueBar(cfg, raw) {
 const bar = $('ktmQueueBar');
 if (!bar) return;
 const pending = pendingOutgoingMessagesForRoom(cfg, raw);
 if (!pending.length) {
  bar.hidden = true;
  if (bar.dataset.renderSig !== '') {
   bar.dataset.renderSig = '';
   bar.replaceChildren();
  }
  return;
 }
 const isMulti = cfg && (cfg.type === 'group' || cfg.type === 'all');
 const sig = [
  cfg ? cfg.id : '',
  lang,
  ...pending.map(m => String(m.id) + ':' + text(m.to_id) + ':' + text(m.text).slice(0, 40)),
 ].join('|');
 bar.hidden = false;
 if (bar.dataset.renderSig === sig) return;
 bar.dataset.renderSig = sig;
 const frag = document.createDocumentFragment();
 frag.append(el('span', 'ktm-queue-label', t('⏳ 대기 중 (' + pending.length + ')', '⏳ Queued (' + pending.length + ')')));
 const list = el('div', 'ktm-queue-list');
 for (const m of pending) {
  const chip = el('span', 'ktm-queue-chip');
  if (isMulti && m.to_id) {
   chip.append(el('span', 'ktm-queue-target', '@' + displayName(linkEndpointId(m.to_id), m.to_alias)));
  }
  const rawBody = text(m.text).replace(/\s+/g, ' ').trim();
  const hasAtt = Array.isArray(m.attachments) && m.attachments.length > 0;
  const preview = rawBody ? clipText(rawBody, 28) : (hasAtt ? ('📎 ' + clipText(text(m.attachments[0].name) || t('첨부파일', 'Attachment'), 22)) : t('(내용 없음)', '(empty)'));
  const prevEl = el('span', 'ktm-queue-preview', preview);
  prevEl.title = rawBody || preview;
  const cancelBtn = el('button', 'ktm-queue-cancel', '✕');
  cancelBtn.type = 'button';
  cancelBtn.title = t('전송 취소', 'Cancel queued message');
  cancelBtn.setAttribute('aria-label', t('전송 취소', 'Cancel queued message'));
  cancelBtn.addEventListener('click', event => {
   event.stopPropagation();
   void cancelQueuedMessage(m.id, cancelBtn);
  });
  chip.append(prevEl, cancelBtn);
  list.append(chip);
 }
 frag.append(list);
 const clearAllBtn = el('button', 'ktm-queue-clear-all', t('모두 삭제', 'Clear all'));
 clearAllBtn.type = 'button';
 clearAllBtn.title = t('대기열 모두 삭제', 'Clear all queued messages');
 clearAllBtn.setAttribute('aria-label', t('대기열 모두 삭제', 'Clear all queued messages'));
 clearAllBtn.addEventListener('click', event => {
  event.stopPropagation();
  void cancelAllQueuedMessagesForRoom(pending, clearAllBtn);
 });
 frag.append(clearAllBtn);
 bar.replaceChildren(frag);
}
function renderMessengerWorkBar(cfg) {
 const bar = $('ktmWorkBar'), toggleBtn = $('ktmWorkToggle'), textEl = $('ktmWorkText'), cntEl = $('ktmWorkCount'), detailEl = $('ktmWorkDetail');
 if (!bar || !toggleBtn || !textEl || !cntEl || !detailEl) return;
 if (cfg && ktmWorkRoomId !== cfg.id) { ktmWorkRoomId = cfg.id; ktmWorkExpanded = false; }
 const items = activeWorkForRoom(cfg);
 if (!items.length) {
  bar.hidden = true;
  bar.classList.remove('waiting', 'expanded');
  detailEl.hidden = true;
  detailEl.replaceChildren();
  toggleBtn.setAttribute('aria-expanded', 'false');
  ktmWorkExpanded = false;
  return;
 }
 const primary = items[0];
 const isPresence = Boolean(primary.presence_reason);
 const isWait = primary.state === 'waiting' || isPresence;
 const mmss = formatWorkMmSs(primary.since);
 const prefix = isPresence
  ? ('⏳ ' + primary.name)
  : (isWait
   ? ('⏳ ' + primary.name + ' ' + t('승인 대기','Awaiting approval') + (mmss ? ' (' + mmss + ')' : ''))
   : ('⚡ ' + primary.name + ' ' + t('작업 중','Working') + (mmss ? ' (' + mmss + ')' : '')));
 const summaryText = primary.detail ? (prefix + ' · ' + primary.detail) : prefix;
 bar.hidden = false;
 bar.classList.toggle('waiting', isWait);
 bar.classList.toggle('expanded', ktmWorkExpanded);
 setTextIfChanged(textEl, summaryText);
 if (items.length > 1) {
  cntEl.hidden = false;
  setTextIfChanged(cntEl, '+' + (items.length - 1) + t('건',''));
 } else {
  cntEl.hidden = true;
 }
 toggleBtn.setAttribute('aria-expanded', String(ktmWorkExpanded));
 detailEl.hidden = !ktmWorkExpanded;
 if (ktmWorkExpanded) {
  const frag = document.createDocumentFragment();
  for (const it of items) {
   const row = el('div', 'ktm-work-item' + ((it.state === 'waiting' || it.presence_reason) ? ' waiting' : ''));
   const top = el('div', 'ktm-work-item-top');
   top.append(el('span', 'ktm-work-item-dot'), el('span', 'ktm-work-item-name', it.name));
   if (it.isSubAgent) top.append(el('span', 'ktm-work-item-sub', it.hostLabel ? (t('서브 · ','Sub · ') + it.hostLabel) : t('서브 에이전트','Sub-agent')));
   top.append(el('span', 'ktm-work-item-badge', it.state === 'waiting' ? t('승인 대기','Waiting') : (it.presence_reason ? t('대기','Waiting') : t('작업 중','Working'))));
   const elapsed = formatWorkMmSs(it.since);
   if (elapsed) top.append(el('span', 'ktm-work-item-time', elapsed));
   row.append(top);
   if (it.detail) row.append(el('div', 'ktm-work-item-detail', it.detail));
   frag.append(row);
  }
  detailEl.replaceChildren(frag);
 }
}
const readAckInFlight = new Set();

function isMeSender(peerId) {
 const id = text(peerId), me = mePeer();
 return id === 'dashboard' || (me && id === me.id);
}
function parseObjectThreadRoomId(roomId) {
 if (typeof roomId !== 'string') return null;
 const match = /^(schedule|approval):(\d+)$/.exec(roomId.trim());
 if (!match) return null;
 const objectId = Number(match[2]);
 return Number.isInteger(objectId) && objectId > 0 ? { kind: match[1], objectId, roomId: match[1] + ':' + objectId } : null;
}
function isObjectThreadRoomId(roomId) {
 return parseObjectThreadRoomId(roomId) !== null;
}
const objectThreadInfoCache = new Map();
function objectThreadInfoKey(kind, objectId) {
 return text(kind) + ':' + text(objectId);
}
function rememberObjectThreadInfo(info) {
 if (!info || !info.kind || info.id == null) return null;
 const kind = text(info.kind);
 const objectId = Number(info.id);
 if (!Number.isInteger(objectId) || objectId <= 0) return null;
 const key = objectThreadInfoKey(kind, objectId);
 const targetIds = Array.isArray(info.target_peer_ids) ? info.target_peer_ids.map(text).filter(Boolean) : [];
 const normalized = {
  kind,
  objectId,
  roomId: text(info.room_id || info.roomId) || key,
  name: text(info.name) || '',
  targetPeerIds: targetIds,
  workerId: text(info.worker_id || info.workerId) || '',
  workerActive: info.worker_active === true || info.workerActive === true,
 };
 objectThreadInfoCache.set(key, normalized);
 return normalized;
}
function objectThreadCachedInfo(kind, objectId) {
 return objectThreadInfoCache.get(objectThreadInfoKey(kind, objectId)) || null;
}
function objectThreadSnapshotItem(kind, objectId) {
 const id = Number(objectId);
 if (!Number.isInteger(id) || id <= 0) return null;
 if (kind === 'schedule') {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  const items = st && Array.isArray(st.items) ? st.items : [];
  return items.find(x => x && Number(x.id) === id) || null;
 }
 if (kind === 'approval') {
  const approvals = displayed && Array.isArray(displayed.approvals) ? displayed.approvals : [];
  return approvals.find(x => x && Number(x.id) === id) || null;
 }
 return null;
}
function objectThreadWorkerAssignable(peer) {
 if (!peer) return false;
 if (!online(peer) || isMuted(peer)) return false;
 if (text(peer.role).toLowerCase() === 'human' || text(peer.kind) === 'openbot-host') return false;
 return true;
}
function objectThreadTargetId(kind, objectId, cached = null) {
 if (cached && cached.workerId) return cached.workerActive ? cached.workerId : '';
 const item = objectThreadSnapshotItem(kind, objectId);
 if (!item) return '';
 const candidate = kind === 'schedule'
  ? text(item.bot_id || item.bot || item.peer_id || '')
  : text(item.requester_id || item.requester_peer_id || item.from_id || '');
 if (!candidate) return '';
 const peer = peers().find(p => p.id === candidate);
 return objectThreadWorkerAssignable(peer) ? candidate : '';
}
function objectThreadDisplayName(kind, objectId, cached = null) {
 if (cached && cached.name) return cached.name;
 const item = objectThreadSnapshotItem(kind, objectId);
 const title = item ? text(item.title || item.summary || '').trim() : '';
 if (kind === 'schedule') return title ? t('일정 · ' + title, 'Schedule · ' + title) : t('일정 #' + objectId, 'Schedule #' + objectId);
 return title ? t('승인 · ' + title, 'Approval · ' + title) : t('승인 #' + objectId, 'Approval #' + objectId);
}
function objectThreadKindLabel(kind) {
 return kind === 'schedule' ? t('일정', 'Schedule') : t('승인', 'Approval');
}
async function openObjectThread(kind, objectId) {
 const parsedKind = text(kind);
 const id = Number(objectId);
 if ((parsedKind !== 'schedule' && parsedKind !== 'approval') || !Number.isInteger(id) || id <= 0) return null;
 const fallbackRoomId = parsedKind + ':' + id;
 try {
  const res = await api('/api/rooms/object-thread', {
   method: 'POST',
   body: JSON.stringify({ kind: parsedKind, id }),
  });
  const roomId = text(res && res.room_id).trim() || fallbackRoomId;
  rememberObjectThreadInfo({
   kind: parsedKind,
   id,
   room_id: roomId,
   name: text(res && res.name),
   target_peer_ids: res && res.target_peer_ids,
   worker_id: res && res.worker_id,
   worker_active: res && res.worker_active,
  });
  openMessengerRoom(roomId, { explicitJump: true });
  return roomId;
 } catch (err) {
  status('statusLine', '⚠️ ' + (err && err.message ? err.message : t('객체 스레드를 열 수 없습니다.', 'Unable to open object thread.')), 'error');
  if (typeof showToast === 'function') showToast(t('객체 스레드를 열 수 없습니다.', 'Unable to open object thread.'), 'warn');
  return null;
 }
}
function jumpBackToObjectThreadSource(cfg) {
 const parsed = cfg && cfg.objectThread ? cfg.objectThread : parseObjectThreadRoomId(cfg && cfg.id);
 if (!parsed) return;
 closeMessengerIfOpenForNav();
 if (parsed.kind === 'schedule') {
  void openCeoInboxSchedule({ id: parsed.objectId });
  return;
 }
 ceoInboxState.lane = 'decide';
 openCeoInboxDrawer();
}
function isTaskRoomId(roomId) {
 return typeof roomId === 'string' && roomId.startsWith('task:');
}
function taskIdFromRoomId(roomId) {
 if (!isTaskRoomId(roomId)) return null;
 const id = Number(roomId.slice(5));
 return Number.isInteger(id) && id > 0 ? id : null;
}
function taskForRoomId(roomId) {
 const tid = taskIdFromRoomId(roomId);
 if (!tid) return null;
 return boardTasks().find(x => Number(x.id) === tid) || null;
}
function taskStatusLabel(status) {
 if (status === 'in_progress') return t('진행 중','In Progress');
 if (status === 'review') return t('확인 필요','Review');
 if (status === 'done') return t('완료','Done');
 return t('대기','Queued');
}
function roomConfig(roomId) {
 const bots = botPeers(), botIds = bots.map(p => p.id);
 if (roomId === 'history') {
  return {id:'history',type:'history',name:t('전체 대화기록','All History'),members:botIds,sendTargets:[]};
 }
 if (roomId === 'all') {
  const activeBots = bots.filter(p => !isMuted(p));
  const onlineIds = activeBots.filter(online).map(p => p.id);
  const sendTargets = allRoomScope === 'online' ? onlineIds : activeBots.map(p => p.id);
  return {id:'all',type:'all',name:t('전체 대화방','All Room'),members:botIds,sendTargets};
 }
 if (roomId.startsWith('direct:')) {
  const pid = roomId.slice(7);
  const peer = peers().find(p => p.id === pid);
  const sendTargets = pid && !isMuted(peer) ? [pid] : [];
  return {id:roomId,type:'direct',name:peer ? peerLabel(peer) : pid,members:pid ? [pid] : [],sendTargets};
 }
 if (roomId.startsWith('peer:')) {
  const [idA = '', idB = ''] = roomId.slice(5).split(':');
  const members = [idA, idB].filter(Boolean);
  const sendTargets = members.filter(id => !isMuted(peers().find(p => p.id === id)));
  return {id:roomId,type:'peer_pair',name:displayName(idA) + ' ↔ ' + displayName(idB),members,sendTargets};
 }
 const objectThread = parseObjectThreadRoomId(roomId);
 if (objectThread || (typeof roomId === 'string' && /^(schedule|approval):/.test(roomId.trim()))) {
  const info = objectThread || { kind: roomId.split(':', 1)[0], objectId: null, roomId: roomId.trim() };
  const cached = objectThreadCachedInfo(info.kind, info.objectId);
  const targetId = objectThreadTargetId(info.kind, info.objectId, cached);
  const targetPeer = targetId ? peers().find(p => p.id === targetId) : null;
  const sendTargets = targetId && !isMuted(targetPeer) ? [targetId] : [];
  return {
   id: roomId,
   type: 'object_thread',
   objectThread: info,
   objectKind: info.kind,
   objectId: info.objectId,
   name: objectThreadDisplayName(info.kind, info.objectId, cached),
   members: targetId ? [targetId] : [],
   sendTargets,
   noteMode: !targetId,
   targetPeer,
  };
 }
 if (isTaskRoomId(roomId)) {
  const tid = taskIdFromRoomId(roomId);
  const tk = taskForRoomId(roomId);
  const grp = customRooms.find(r => r.id === roomId);
  const baseMembers = grp && grp.members.length
   ? grp.members
   : (tk && Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : []);
  const valid = baseMembers.filter(id => peers().some(p => p.id === id));
  const members = valid.length ? valid : baseMembers;
  const activeMembers = members.filter(id => !isMuted(peers().find(p => p.id === id)));
  const rawName = grp ? text(grp.name).trim() : '';
  const taskTitle = tk ? text(tk.title).trim() : '';
  const prefix = tid ? ('#' + tid + ' ') : '';
  let label = '';
  if (rawName) {
   label = (tid && !rawName.startsWith('#' + tid) && taskTitle && rawName === taskTitle) ? (prefix + rawName) : rawName;
  } else if (taskTitle) {
   label = prefix + taskTitle;
  } else if (tid) {
   label = t('업무 #' + tid, 'Task #' + tid);
  } else {
   label = t('업무 주제방', 'Task Topic Room');
  }
  return {
   id:roomId,
   type:'group',
   isTaskRoom:true,
   taskId:tid,
   task:tk,
   name:label,
   rawName:rawName || taskTitle,
   members,
   sendTargets:activeMembers,
   bot_relay:Boolean(grp && grp.bot_relay),
  };
 }
 const grp = customRooms.find(r => r.id === roomId);
 if (grp) {
  const valid = grp.members.filter(id => peers().some(p => p.id === id));
  const members = valid.length ? valid : grp.members;
  const activeMembers = members.filter(id => !isMuted(peers().find(p => p.id === id)));
  const label = grp.name.trim() || members.map(id => displayName(id)).join(', ') || t('그룹 대화방','Group Room');
  return {id:grp.id,type:'group',isTaskRoom:false,name:label,rawName:grp.name,members,sendTargets:activeMembers,bot_relay:Boolean(grp.bot_relay)};
 }
 return roomConfig('all');
}
// Classify every message into its logical room ('all' | 'grp:...' | 'task:<id>' | 'direct:<botId>' | 'peer:a:b')
// so 1:1 bot orders, task topic rooms, and bot-to-bot chats never leak into 전체 대화방 or other rooms, while 전체 대화기록 shows everything.
function buildRoomIndex(rawList) {
 const sorted = (Array.isArray(rawList) ? rawList : []).filter(Boolean).slice().sort((a,b) => (Date.parse(a.sent_at)||0) - (Date.parse(b.sent_at)||0) || (num(a.id) - num(b.id)));
 const me = mePeer(), meId = me ? me.id : '';
 // Group legacy (room_id == null) fan-out broadcasts sent by "나" to >=2 distinct bots within 4s.
 const legacyFanoutRoom = new Map(), visited = new Set();
 for (let i = 0; i < sorted.length; i++) {
  const m = sorted[i];
  if (visited.has(m) || text(m.room_id) || !isMeSender(linkEndpointId(m.from_id))) continue;
  const attKey = Array.isArray(m.attachments) ? m.attachments.map(a => a.id).join(',') : '';
  const stamp = Date.parse(m.sent_at) || 0;
  const group = [m], targetSet = new Set([linkEndpointId(m.to_id)]);
  for (let j = i + 1; j < sorted.length; j++) {
   const n = sorted[j];
   if (visited.has(n)) continue;
   const nStamp = Date.parse(n.sent_at) || 0;
   if (nStamp - stamp > 4000) break;
   if (text(n.room_id) || !isMeSender(linkEndpointId(n.from_id))) continue;
   const nAttKey = Array.isArray(n.attachments) ? n.attachments.map(a => a.id).join(',') : '';
   const toB = linkEndpointId(n.to_id);
   if (text(n.text) === text(m.text) && nAttKey === attKey && !targetSet.has(toB)) {
    group.push(n); targetSet.add(toB);
   }
  }
  if (group.length >= 2) {
   const exactGrp = customRooms.find(r => r.id.startsWith('grp:') && r.members.length === targetSet.size && r.members.every(id => targetSet.has(id)));
   const assigned = exactGrp ? exactGrp.id : 'all';
   for (const item of group) { visited.add(item); legacyFanoutRoom.set(item, assigned); }
  }
 }
 const map = new Map(), lastOutRoomByBot = new Map();
 for (const m of sorted) {
  const f = linkEndpointId(m.from_id), t = linkEndpointId(m.to_id);
  const fromMe = isMeSender(f), toMe = isMeSender(t);
  const explicit = text(m.room_id).trim();
  let room = explicit;
  if (!room) {
   if (fromMe) room = legacyFanoutRoom.get(m) || ('direct:' + t);
   else if (toMe) room = lastOutRoomByBot.get(f) || ('direct:' + f);
   else room = 'peer:' + [f, t].sort().join(':');
  } else if (room.startsWith('peer:')) {
   const pair = room.slice(5).split(':').map(s => s.trim()).filter(Boolean);
   if (pair.length === 2) room = 'peer:' + pair.sort().join(':');
  }
  if (fromMe && t) {
   lastOutRoomByBot.set(t, room);
   const targetPeer = peers().find(p => p.id === t);
   if (targetPeer && targetPeer.host_id) lastOutRoomByBot.set(targetPeer.host_id, room);
  }
  map.set(m, room);
 }
 return {sorted, map};
}
function roomRawMessages(cfg, index = null) {
 const all = messengerMessagePool(cfg ? cfg.id : '');
 const {sorted, map} = index || buildRoomIndex(all);
 if (cfg.type === 'history') return sorted;
 if (cfg.type === 'all') return sorted.filter(m => map.get(m) === 'all');
 if (cfg.type === 'direct') {
  const pid = cfg.members[0];
  return sorted.filter(m => map.get(m) === 'direct:' + pid);
 }
 if (cfg.type === 'peer_pair') return sorted.filter(m => map.get(m) === cfg.id);
 // Custom group rooms strictly show only conversations belonging to that group (never 1:1 DMs or private bot-to-bot chats).
 return sorted.filter(m => map.get(m) === cfg.id);
}
// Collapse fan-out messages (sent by "나", or by a bot in group/all rooms) within 4s into one KakaoTalk bubble with unread count.
function groupRoomTimeline(rawMessages, cfg, roomMap = null) {
 const out = [];
 for (const m of rawMessages) {
  const f = linkEndpointId(m.from_id), t = linkEndpointId(m.to_id);
  const fromMe = isMeSender(f);
  const attKey = Array.isArray(m.attachments) ? m.attachments.map(a => a.id).join(',') : '';
  const stamp = Date.parse(m.sent_at) || 0;
  const room = roomMap ? (roomMap.get(m) || text(m.room_id)) : text(m.room_id);
  const replyToId = num(m.reply_to_id) || null;
  const isGroupOrAll = cfg.type === 'group' || cfg.type === 'all' || (cfg.type === 'history' && (room === 'all' || room.startsWith('grp:') || room.startsWith('task:')));
  let matchPrev = null;
  if (cfg.type !== 'direct' && (fromMe || isGroupOrAll)) {
   for (let k = out.length - 1; k >= 0; k--) {
    const cand = out[k];
    if (Math.abs(stamp - cand.stamp) > 4000) break;
    if (cand.room !== room || cand.text !== text(m.text) || cand.attKey !== attKey) continue;
    if (cand.recipients.some(r => r.id === t)) continue;
    if (fromMe) {
     if (cand.fromMe && cand.replyToId === replyToId) { matchPrev = cand; break; }
    } else if (isGroupOrAll) {
     if (!cand.fromMe && cand.fromId === f) { matchPrev = cand; break; }
    }
   }
  }
  if (matchPrev) {
   matchPrev.recipients.push({id:t,msg_id:m.id,delivered:delivered(m),replied_at:m.replied_at ?? null,unanswered_cleared_at:m.unanswered_cleared_at ?? null,sent_at:m.sent_at});
   if (matchPrev.unanswered_cleared_at && !m.unanswered_cleared_at) matchPrev.unanswered_cleared_at = null;
   if (m.id != null) matchPrev.ids.push(m.id);
   if (!delivered(m)) matchPrev.undelivered += 1;
   continue;
  }
  out.push({
   id:m.id,ids:m.id != null ? [m.id] : [],fromId:f,toId:t,fromAlias:m.from_alias,fromMe,text:text(m.text),sent_at:m.sent_at,stamp,
   attachments:m.attachments,attKey,room,
   unanswered_cleared_at:m.unanswered_cleared_at ?? null,
   replyToId,replyToFromId:text(m.reply_to_from_id || ''),replyToAlias:text(m.reply_to_alias || ''),replyToText:text(m.reply_to_text || ''),
   recipients:[{id:t,msg_id:m.id,delivered:delivered(m),replied_at:m.replied_at ?? null,unanswered_cleared_at:m.unanswered_cleared_at ?? null,sent_at:m.sent_at}],
   undelivered:delivered(m) ? 0 : 1,
   raw:m
  });
 }
 return out;
}
function unreadForMe(messages, filterFn) {
 const me = mePeer(); if (!me) return [];
 return (Array.isArray(messages) ? messages : []).filter(m => m && !delivered(m) && linkEndpointId(m.to_id) === me.id && (!filterFn || filterFn(m)));
}
function syncOsAppBadge(count) {
 try {
  if (count > 0 && typeof navigator.setAppBadge === 'function') {
   navigator.setAppBadge(count).catch(() => {});
  } else if (count === 0 && typeof navigator.clearAppBadge === 'function') {
   navigator.clearAppBadge().catch(() => {});
  }
 } catch {}
}
const ceoInboxState = {
 lane: 'decide',
 data: null,
 loading: false,
 open: false,
 refreshTimer: null,
 refreshInFlight: null,
};
function ceoInboxViewerId() {
 const me = typeof mePeer === 'function' ? mePeer() : null;
 return me && me.id ? String(me.id) : '';
}
function ceoInboxFmtTime(iso) {
 const raw = text(iso).trim();
 if (!raw) return '';
 const date = new Date(raw);
 if (!Number.isFinite(date.getTime())) return raw;
 try {
  return date.toLocaleString(lang === 'en' ? 'en-US' : 'ko-KR', {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'});
 } catch {
  return raw;
 }
}
function updateCeoInboxBadge(counts) {
 const badge = $('ceoInboxBadge');
 if (!badge) return;
 const total = num(counts && counts.total_action);
 badge.hidden = total === 0;
 badge.textContent = total > 99 ? '99+' : String(total);
 badge.title = total > 0 ? t('결정·막힘·회신 필요 ' + total + '건', total + ' decisions, blockers, or replies need attention') : '';
 const btn = $('openCeoInboxBtn');
 if (btn) btn.setAttribute('aria-label', total > 0 ? t('인박스 열기 (확인 필요 ' + total + '건)', 'Open Inbox (' + total + ' need attention)') : t('인박스 열기', 'Open Inbox'));
 if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
 if (typeof syncSimplePendingPill === 'function') syncSimplePendingPill(num(counts && counts.decide) + num(counts && counts.unblock));
}
function syncCeoInboxText() {
 const title = $('ceoInboxTitle');
 if (title) title.textContent = t('인박스', 'Inbox');
 const sub = $('ceoInboxSub');
 if (sub) sub.textContent = t('결정부터 먼저, 필요한 행동만 모았습니다.', 'Decision-first: only what needs action.');
 const label = $('openCeoInboxLabel');
 if (label) label.textContent = t('인박스', 'Inbox');
 const btn = $('openCeoInboxBtn');
 if (btn) {
  btn.setAttribute('aria-label', t('인박스 열기', 'Open Inbox'));
  btn.title = t('인박스 열기', 'Open Inbox');
 }
 const close = $('ceoInboxClose');
 if (close) {
  close.setAttribute('aria-label', t('인박스 닫기', 'Close Inbox'));
  close.title = t('인박스 닫기', 'Close Inbox');
 }
 const clearAllBtn = $('ceoInboxClearAllRespondBtn');
 if (clearAllBtn) {
  const clearAllLabel = t('모두 확인함', 'Clear all');
  clearAllBtn.textContent = clearAllLabel;
  clearAllBtn.setAttribute('aria-label', t('회신 항목 모두 확인함으로 표시', 'Mark all respond items as reviewed'));
  clearAllBtn.title = clearAllLabel;
 }
 const lanes = {
  decide: t('결정', 'Decide'),
  unblock: t('막힘', 'Unblock'),
  respond: t('회신', 'Respond'),
  activity: t('활동', 'Activity'),
 };
 for (const [lane, labelText] of Object.entries(lanes)) {
  const tab = document.querySelector('#ceoInboxTabs .ceo-inbox-tab[data-lane="' + lane + '"]');
  const labelNode = tab ? tab.querySelector('.ceo-inbox-tab-label') : null;
  if (labelNode) labelNode.textContent = labelText;
  if (tab) tab.setAttribute('aria-label', labelText);
 }
}
function ceoInboxCounts() {
 const counts = ceoInboxState.data && ceoInboxState.data.counts ? ceoInboxState.data.counts : {};
 return {
  decide: num(counts.decide),
  unblock: num(counts.unblock),
  respond: num(counts.respond),
  activity: num(counts.activity),
  total_action: num(counts.total_action),
 };
}
function renderCeoInboxTabs() {
 const counts = ceoInboxCounts();
 const countNodes = {
  decide: $('ceoInboxCountDecide'),
  unblock: $('ceoInboxCountUnblock'),
  respond: $('ceoInboxCountRespond'),
  activity: $('ceoInboxCountActivity'),
 };
 for (const [lane, node] of Object.entries(countNodes)) {
  if (node) node.textContent = String(counts[lane] || 0);
 }
 for (const tab of document.querySelectorAll('#ceoInboxTabs .ceo-inbox-tab')) {
  const selected = tab.getAttribute('data-lane') === ceoInboxState.lane;
  tab.setAttribute('aria-selected', String(selected));
 }
}
function ceoInboxReasonLabel(reason) {
 if (reason === 'review') return t('확인 필요', 'Needs review');
 if (reason === 'overdue') return t('기한 지남', 'Overdue');
 if (reason === 'wakeup_max_reached') return t('자동 깨우기 한도', 'Wakeup limit reached');
 return text(reason || '');
}
function ceoInboxItemButton(item, kindLabel, metaParts, preview) {
 const btn = el('button', 'ceo-inbox-item');
 btn.type = 'button';
 const top = el('div', 'ceo-inbox-item-top');
 top.append(el('h3', 'ceo-inbox-item-title', item && item.title ? item.title : kindLabel), el('span', 'ceo-inbox-chip', kindLabel));
 btn.append(top);
 const meta = el('div', 'ceo-inbox-item-meta');
 for (const part of metaParts) {
  if (!part) continue;
  meta.append(el('span', '', part));
 }
 if (meta.childNodes.length) btn.append(meta);
 if (preview) btn.append(el('p', 'ceo-inbox-item-preview', preview));
 return btn;
}
function closeCeoInboxDrawer(restoreFocus = true) {
 const drawer = $('ceoInboxDrawer');
 const btn = $('openCeoInboxBtn');
 ceoInboxState.open = false;
 if (drawer) {
  drawer.classList.remove('is-open');
  drawer.hidden = true;
 }
 if (btn) btn.setAttribute('aria-expanded', 'false');
 if (restoreFocus) {
  let focusTarget = btn;
  if (!focusTarget || focusTarget.offsetParent === null) {
   const mobileBtn = $('mobileMenuBtn');
   const moreBtn = $('moreToolsBtn');
   const isMobileWidth = typeof window !== 'undefined' && Number(window.innerWidth) <= 760;
   if (isMobileWidth && mobileBtn && mobileBtn.offsetParent !== null) focusTarget = mobileBtn;
   else if (moreBtn && moreBtn.offsetParent !== null) focusTarget = moreBtn;
   else if (mobileBtn && mobileBtn.offsetParent !== null) focusTarget = mobileBtn;
  }
  if (focusTarget && typeof focusTarget.focus === 'function') focusTarget.focus();
 }
}
async function openCeoInboxTask(item) {
 if (!item || item.id == null) return;
 const itemId = String(item.id);
 let task = boardTasks().find(row => String(row && row.id) === itemId) || null;
 if (!task) {
  let resp = null;
  try {
   resp = await api('/api/tasks/' + encodeURIComponent(itemId));
  } catch {
   resp = null;
  }
  if (resp && resp.task && String(resp.task.id) === itemId) {
   task = resp.task;
   if (displayed && typeof displayed === 'object') {
    const rows = Array.isArray(displayed.tasks) ? displayed.tasks : [];
    if (!rows.some(row => String(row && row.id) === itemId)) {
     displayed = {...displayed, tasks: [...rows, task]};
    }
   }
  }
 }
 if (!task) {
  if (typeof showToast === 'function') showToast(t('업무를 불러올 수 없습니다.', 'Task is unavailable.'), 'warn');
  return;
 }
 if (inspectorTaskId != null && Number(inspectorTaskId) !== Number(task.id)) closeTaskInspector(false);
 ceoInboxPinnedTask = task;
 closeCeoInboxDrawer(false);
 if (typeof setBoardMode === 'function') setBoardMode(true);
 if (typeof focusBoardTask === 'function') {
  focusBoardTask(item.id);
  requestAnimationFrame(() => { if (typeof openTaskInspector === 'function') openTaskInspector(item.id); });
 }
}
async function openCeoInboxSchedule(item) {
 if (!item || item.id == null) return;
 const itemId = String(item.id);
 let resp = null;
 try {
  resp = await api('/api/schedules/' + encodeURIComponent(itemId));
 } catch {
  resp = null;
 }
 const exact = resp && resp.schedule && String(resp.schedule.id) === itemId ? resp.schedule : null;
 if (!exact) {
  if (typeof showToast === 'function') showToast(t('일정을 불러올 수 없습니다.', 'Schedule is unavailable.'), 'warn');
  return;
 }
 const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
 if (st) {
  if (Array.isArray(resp.bots)) {
   st.bots = resp.bots;
   if (typeof populateScheduleEditOptions === 'function') populateScheduleEditOptions();
  }
  if (!Array.isArray(resp.bots) && !(Array.isArray(st.bots) && st.bots.length) && typeof loadSchedules === 'function') {
   await loadSchedules({ silent: true });
  }
 }
 closeCeoInboxDrawer(false);
 if (typeof openScheduleInspector === 'function') openScheduleInspector(exact);
}
function openCeoInboxRespond(item) {
 closeCeoInboxDrawer(false);
 if (!item) return;
 const roomId = text(item.room_id).trim() || (item.peer_id ? 'direct:' + item.peer_id : 'all');
 openMessengerRoom(roomId);
}
function openCeoInboxActivity(item) {
 if (!item) return;
 if (item.kind === 'task') {
  return openCeoInboxTask(item);
 }
 closeCeoInboxDrawer(false);
 const roomId = text(item.room_id).trim();
 if (roomId) openMessengerRoom(roomId);
}
function ceoInboxApprovalDrafts() {
 if (!(ceoInboxState.approvalDrafts instanceof Map)) ceoInboxState.approvalDrafts = new Map();
 return ceoInboxState.approvalDrafts;
}
function captureCeoInboxApprovalDrafts() {
 const drafts = ceoInboxApprovalDrafts();
 const list = $('ceoInboxList');
 if (!list || ceoInboxState.lane !== 'decide') return drafts;
 for (const card of list.querySelectorAll('.kt-approval-card')) {
  const id = text(card && card.dataset ? card.dataset.approvalId : '').trim();
  if (!id) continue;
  const editor = card.querySelector('.kt-approval-note-editor');
  const input = card.querySelector('.kt-approval-note-input');
  const noteOpen = Boolean(editor && !editor.hidden);
  const noteValue = input ? String(input.value || '') : '';
  const hadFocus = Boolean(input && document.activeElement === input);
  const previous = drafts.get(id);
  if (!noteOpen && !noteValue && !hadFocus && !previous) continue;
  drafts.set(id, {
   noteOpen,
   noteValue,
   hadFocus,
   selectionStart: hadFocus && input && typeof input.selectionStart === 'number' ? input.selectionStart : null,
   selectionEnd: hadFocus && input && typeof input.selectionEnd === 'number' ? input.selectionEnd : null,
  });
 }
 return drafts;
}
function restoreCeoInboxApprovalDrafts() {
 const list = $('ceoInboxList');
 if (!list || ceoInboxState.lane !== 'decide') return;
 const drafts = ceoInboxApprovalDrafts();
 const cards = [...list.querySelectorAll('.kt-approval-card')];
 const renderedIds = new Set(cards.map(card => text(card && card.dataset ? card.dataset.approvalId : '').trim()).filter(Boolean));
 for (const id of drafts.keys()) {
  if (!renderedIds.has(id)) drafts.delete(id);
 }
 for (const card of cards) {
  const id = text(card && card.dataset ? card.dataset.approvalId : '').trim();
  const draft = id ? drafts.get(id) : null;
  if (!draft) continue;
  const editor = card.querySelector('.kt-approval-note-editor');
  const input = card.querySelector('.kt-approval-note-input');
  if (!editor || !input) continue;
  if (draft.noteOpen) editor.hidden = false;
  if (draft.noteValue) input.value = draft.noteValue;
  if (draft.hadFocus) {
   const selectionStart = typeof draft.selectionStart === 'number' ? draft.selectionStart : null;
   const selectionEnd = typeof draft.selectionEnd === 'number' ? draft.selectionEnd : selectionStart;
   requestAnimationFrame(() => {
    input.focus();
    if (selectionStart !== null && typeof input.setSelectionRange === 'function') {
     input.setSelectionRange(selectionStart, selectionEnd);
    }
   });
  }
 }
}
function renderCeoInboxItems() {
 const list = $('ceoInboxList');
 const empty = $('ceoInboxEmpty');
 if (!list) return;
 captureCeoInboxApprovalDrafts();
 list.replaceChildren();
 const data = ceoInboxState.data || {};
 const lane = ceoInboxState.lane;
 const items = Array.isArray(data[lane]) ? data[lane] : [];
 const showRespondClearAll = lane === 'respond' && items.length > 0;
 const respondBar = $('ceoInboxRespondBar');
 if (respondBar) respondBar.hidden = !showRespondClearAll;
 const clearAllBtn = $('ceoInboxClearAllRespondBtn');
 if (clearAllBtn) clearAllBtn.hidden = !showRespondClearAll;
 if (empty) {
  empty.hidden = items.length > 0;
  empty.textContent = ceoInboxState.loading
   ? t('인박스를 불러오는 중…', 'Loading inbox…')
   : t('이 항목에는 필요한 행동이 없습니다.', 'No action needed in this lane.');
 }
 for (const item of items) {
  if (!item || typeof item !== 'object') continue;
  if (lane === 'decide') {
   const card = renderApprovalCard({...item, status: item.status || 'pending'});
   if (card) list.append(card);
   continue;
  }
  if (lane === 'unblock') {
   const kindLabel = item.kind === 'schedule' ? t('일정', 'Schedule') : t('업무', 'Task');
   const btn = ceoInboxItemButton(item, kindLabel, [
    item.owner_alias || item.owner_id,
    ceoInboxReasonLabel(item.reason),
    item.due_at ? ceoInboxFmtTime(item.due_at) : '',
   ], '');
   btn.addEventListener('click', () => {
    if (item.kind === 'schedule') void openCeoInboxSchedule(item);
    else void openCeoInboxTask(item);
   });
   list.append(btn);
   continue;
  }
  if (lane === 'respond') {
   const row = el('div', 'ceo-inbox-respond-row');
   const btn = ceoInboxItemButton(item, t('회신', 'Respond'), [
    item.peer_alias || item.peer_id,
    num(item.count) > 1 ? t(num(item.count) + '건', num(item.count) + ' messages') : '',
    item.oldest_sent_at ? ceoInboxFmtTime(item.oldest_sent_at) : '',
   ], item.preview || '');
   btn.addEventListener('click', () => openCeoInboxRespond(item));
   const clearBtn = el('button', 'ceo-inbox-respond-clear', t('확인함', 'Dismiss'));
   clearBtn.type = 'button';
   clearBtn.setAttribute('aria-label', t((item.peer_alias || item.peer_id || '') + ' 회신 항목 확인함으로 표시', 'Dismiss respond item from ' + (item.peer_alias || item.peer_id || '')));
   clearBtn.addEventListener('click', () => {
    if (typeof clearCeoInboxRespondItem === 'function') void clearCeoInboxRespondItem(item, clearBtn);
   });
   row.append(btn, clearBtn);
   list.append(row);
   continue;
  }
  const kindLabel = item.kind === 'task' ? t('업무 완료', 'Task done') : t('승인 결과', 'Approval result');
  const actor = item.actor_alias || item.actor_id || item.owner_alias || item.owner_id || item.requester_alias || item.requester_id || '';
  const btn = ceoInboxItemButton(item, kindLabel, [
   actor,
   item.status,
   item.at ? ceoInboxFmtTime(item.at) : '',
  ], '');
  btn.addEventListener('click', () => openCeoInboxActivity(item));
  list.append(btn);
 }
 restoreCeoInboxApprovalDrafts();
}
function renderCeoInbox() {
 syncCeoInboxText();
 renderCeoInboxTabs();
 renderCeoInboxItems();
 updateCeoInboxBadge(ceoInboxCounts());
 const statusNode = $('ceoInboxStatus');
 if (statusNode) {
  const generated = ceoInboxState.data && ceoInboxState.data.generated_at;
  statusNode.textContent = ceoInboxState.loading
   ? t('최신 인박스 확인 중…', 'Checking the latest inbox…')
   : (generated ? t('업데이트 ', 'Updated ') + ceoInboxFmtTime(generated) : '');
 }
}
function sharedStateStatusLabel(statusValue) {
 const labels = {decided:['확정','Decided'],in_progress:['진행중','In Progress'],blocked:['막힘','Blocked'],done:['완료','Done'],dropped:['중단','Dropped']};
 const pair = labels[text(statusValue)] || [text(statusValue), text(statusValue)];
 return t(pair[0], pair[1]);
}
function updateSharedStatesBadge() {
 const count = sharedStatesState.rows.filter(row => row && row.needs_ceo_decision).length;
 const badge = $('sharedStatesBadge');
 if (badge) { badge.hidden = count < 1; badge.textContent = String(Math.min(count, 99)); }
 const btn = $('openSharedStatesBtn');
 if (btn) btn.setAttribute('aria-label', count ? t('공유 진척·결정 열기 (CEO 결정 ' + count + '건)', 'Open Shared State (' + count + ' need CEO decision)') : t('공유 진척·결정 열기', 'Open Shared State'));
 if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
}
function renderSharedStates() {
 const title = $('sharedStatesTitle');
 if (title) title.textContent = t('공유 진척·결정', 'Shared State');
 const close = $('sharedStatesClose');
 if (close) close.setAttribute('aria-label', t('닫기', 'Close'));
 const toggle = $('toggleSharedStateFormBtn');
 if (toggle) toggle.textContent = t('+ 새 기록', '+ New record');
 const labelText = (id, ko, en) => { const node = $(id); if (node) node.textContent = t(ko, en); };
 labelText('sharedStateTopicLabel', '주제', 'Topic');
 labelText('sharedStateStatusLabel', '상태', 'Status');
 labelText('sharedStateSummaryLabel', '요약', 'Summary');
 labelText('sharedStateNextActionLabel', '다음 행동', 'Next action');
 labelText('sharedStateCeoDecisionLabel', 'CEO 결정 필요', 'CEO decision needed');
 labelText('sharedStateSubmitBtn', '저장', 'Save');
 const form = $('sharedStateForm');
 if (form) {
  const topic = form.elements.namedItem('topic'), summary = form.elements.namedItem('summary'), nextAction = form.elements.namedItem('next_action');
  if (topic) topic.placeholder = t('주제를 입력하세요', 'Enter a topic');
  if (summary) summary.placeholder = t('배경과 현재 상황을 요약하세요', 'Summarize the context and current situation');
  if (nextAction) nextAction.placeholder = t('다음 행동', 'Next action');
  const statusSelect = form.elements.namedItem('status');
  const optionLabels = {decided:t('확정','Decided'),in_progress:t('진행중','In Progress'),blocked:t('막힘','Blocked'),done:t('완료','Done'),dropped:t('중단','Dropped')};
  if (statusSelect && statusSelect.options) for (const option of statusSelect.options) if (optionLabels[option.value]) option.textContent = optionLabels[option.value];
 }
 const sub = $('sharedStatesSub');
 if (sub) sub.textContent = t('팀의 진행 상황과 결정 기록', 'Team progress and decision ledger');
 const filters = $('sharedStatesFilters');
 if (filters) {
  filters.textContent = '';
  for (const item of SHARED_STATE_FILTERS) {
   const button = el('button', '', t(item.ko, item.en));
   button.type = 'button';
   button.setAttribute('aria-pressed', String(sharedStatesState.filter === item.id));
   button.addEventListener('click', () => { sharedStatesState.filter = item.id; renderSharedStates(); });
   filters.append(button);
  }
 }
 const list = $('sharedStatesList');
 if (!list) { updateSharedStatesBadge(); if (typeof renderSchedLedgerStrip === 'function') renderSchedLedgerStrip(); return; }
 list.textContent = '';
 const rows = sharedStatesState.rows.filter(row => {
  if (sharedStatesState.filter === 'needs_ceo') return Boolean(row && row.needs_ceo_decision);
  return sharedStatesState.filter === 'all' || text(row && row.status) === sharedStatesState.filter;
 });
 if (!rows.length) {
  const empty = el('div', 'shared-state-empty', t('표시할 공유 진척·결정 기록이 없습니다.', 'No shared progress or decisions to show.'));
  const add = el('button', 'primary', t('+ 새 공유 진척·결정 기록', '+ New Shared State record'));
  add.type = 'button';
  add.addEventListener('click', () => { const form = $('sharedStateForm'); if (form) { form.hidden = false; const topic = form.elements.namedItem('topic'); if (topic) topic.focus(); } });
  empty.append(add);
  list.append(empty);
  updateSharedStatesBadge();
  if (typeof renderSchedLedgerStrip === 'function') renderSchedLedgerStrip();
  return;
 }
 for (const row of rows) {
  const card = el('article', 'shared-state-card');
  const top = el('div', 'shared-state-card-top');
  top.append(el('span', 'shared-state-chip', sharedStateStatusLabel(row.status)));
  top.append(el('span', 'shared-state-chip', text(row.bot_alias || row.bot_id || t('팀', 'Team'))));
  if (row.needs_ceo_decision) top.append(el('span', 'shared-state-ceo', t('CEO 결정 필요', 'Needs CEO decision')));
  card.append(top, el('h3', '', row.topic || ''));
  card.append(el('p', '', row.summary || ''));
  if (row.next_action) card.append(el('p', '', t('다음 행동: ', 'Next: ') + text(row.next_action)));
  const meta = el('div', 'shared-state-card-meta');
  const stamp = text(row.updated_at || row.created_at || '');
  let localizedStamp = stamp;
  const parsed = new Date(stamp);
  if (stamp && Number.isFinite(parsed.getTime())) localizedStamp = parsed.toLocaleString(lang === 'en' ? 'en-US' : 'ko-KR', {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
  meta.append(el('time', '', localizedStamp));
  card.append(meta);
  const actions = el('div', 'shared-state-actions');
  for (const action of [
   {label:t('확정','Decide'), method:'PATCH', body:{status:'decided',needs_ceo_decision:false}},
   {label:t('완료','Done'), method:'PATCH', body:{status:'done',needs_ceo_decision:false}},
   {label:t('삭제','Delete'), method:'DELETE', body:null},
  ]) {
   const button = el('button', action.method === 'DELETE' ? 'danger' : '', action.label);
   button.type = 'button';
   button.addEventListener('click', async () => {
    button.disabled = true;
    try {
     await api('/api/shared-states/' + encodeURIComponent(String(row.id)), {method:action.method, ...(action.body ? {body:JSON.stringify(action.body)} : {})});
     await refreshSharedStates();
    } catch (error) { const statusNode = $('sharedStatesStatus'); if (statusNode) statusNode.textContent = error && error.status === 404 ? '' : t('기록을 변경하지 못했습니다.', 'Could not update record.'); }
    finally { button.disabled = false; }
   });
   actions.append(button);
  }
  card.append(actions);
  list.append(card);
 }
 updateSharedStatesBadge();
 if (typeof renderSchedLedgerStrip === 'function') renderSchedLedgerStrip();
}
async function refreshSharedStates() {
 if (sharedStatesState.inFlight) return sharedStatesState.inFlight;
 const promise = api('/api/shared-states?active_only=1&limit=100').then(data => {
  const rows = Array.isArray(data) ? data : (data && (data.states || data.items || data.shared_states || data.rows));
  sharedStatesState.rows = Array.isArray(rows) ? rows : [];
 }).catch(error => {
  if (error && error.status === 404) return;
  if (error) { const statusNode = $('sharedStatesStatus'); if (statusNode) statusNode.textContent = t('기록을 불러오지 못했습니다.', 'Could not load shared states.'); }
 }).finally(() => { sharedStatesState.inFlight = null; renderSharedStates(); });
 sharedStatesState.inFlight = promise;
 return promise;
}
function scheduleSharedStatesRefresh(delay = 220) {
 if (sharedStatesState.timer) clearTimeout(sharedStatesState.timer);
 sharedStatesState.timer = setTimeout(() => { sharedStatesState.timer = null; void refreshSharedStates(); }, delay);
}
function closeSharedStatesDrawer(restoreFocus = true) {
 const drawer = $('sharedStatesDrawer');
 const btn = $('openSharedStatesBtn');
 sharedStatesState.open = false;
 if (drawer) { drawer.classList.remove('is-open'); drawer.hidden = true; }
 if (btn) btn.setAttribute('aria-expanded', 'false');
 if (restoreFocus) {
  let focusTarget = btn;
  const isMobileWidth = typeof window !== 'undefined' && Number(window.innerWidth) <= 760;
  if (isMobileWidth && btn && btn.offsetParent === null) focusTarget = $('mobileMenuBtn');
  else if (!btn || btn.offsetParent === null) focusTarget = $('moreToolsBtn');
  if (focusTarget && typeof focusTarget.focus === 'function') focusTarget.focus();
 }
}
function openSharedStatesDrawer() {
 if (typeof ceoInboxState !== 'undefined' && ceoInboxState.open) closeCeoInboxDrawer(false);
 const drawer = $('sharedStatesDrawer');
 const btn = $('openSharedStatesBtn');
 if (!drawer) return;
 sharedStatesState.open = true;
 drawer.hidden = false;
 requestAnimationFrame(() => { if (sharedStatesState.open) drawer.classList.add('is-open'); });
 if (btn) btn.setAttribute('aria-expanded', 'true');
 void refreshSharedStates();
}
function initSharedStates() {
 const form = $('sharedStateForm');
 const trigger = $('openSharedStatesBtn');
 if (trigger) trigger.addEventListener('click', () => sharedStatesState.open ? closeSharedStatesDrawer() : openSharedStatesDrawer());
 const close = $('sharedStatesClose');
 if (close) close.addEventListener('click', () => closeSharedStatesDrawer());
 const toggle = $('toggleSharedStateFormBtn');
 if (toggle) toggle.addEventListener('click', () => { if (form) { form.hidden = !form.hidden; if (!form.hidden) form.elements.namedItem('topic').focus(); } });
 if (form) form.addEventListener('submit', async event => {
  event.preventDefault();
  const errorNode = $('sharedStateFormError');
  if (errorNode) { errorNode.hidden = true; errorNode.textContent = ''; }
  const payload = {
   topic: text(form.elements.namedItem('topic').value).trim(),
   status: form.elements.namedItem('status').value,
   summary: text(form.elements.namedItem('summary').value).trim(),
   next_action: text(form.elements.namedItem('next_action').value).trim(),
   needs_ceo_decision: Boolean(form.elements.namedItem('needs_ceo_decision').checked),
  };
  try {
   await api('/api/shared-states', { method: 'POST', body: JSON.stringify(payload) });
   form.reset(); form.hidden = true; await refreshSharedStates();
  } catch (error) {
   if (error && error.status === 404) return;
   if (errorNode) { errorNode.textContent = t('기록을 저장하지 못했습니다.', 'Could not save record.'); errorNode.hidden = false; }
  }
 });
 document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
  if (document.querySelector('dialog[open]') || ($('moreToolsMenu') && !$('moreToolsMenu').hidden)) return;
  if (sharedStatesState.open) { event.preventDefault(); closeSharedStatesDrawer(true); }
 });
 renderSharedStates();
 void refreshSharedStates();
}
initSharedStates();
async function refreshCeoInbox({ silent = false } = {}) {
 if (ceoInboxState.refreshInFlight) return ceoInboxState.refreshInFlight;
 const hasRenderedData = ceoInboxState.data != null;
 ceoInboxState.loading = true;
 if (!silent || !hasRenderedData) {
  renderCeoInbox();
 } else {
  renderCeoInboxTabs();
  updateCeoInboxBadge(ceoInboxCounts());
 }
 const params = new URLSearchParams();
 params.set('limit', '50');
 const viewerId = ceoInboxViewerId();
 if (viewerId) params.set('viewer_id', viewerId);
 const promise = api('/api/inbox?' + params.toString()).then(data => {
  ceoInboxState.data = data && typeof data === 'object' ? data : null;
 }).catch(() => {
  if (!ceoInboxState.data) updateCeoInboxBadge({total_action: 0});
 }).finally(() => {
  ceoInboxState.loading = false;
  ceoInboxState.refreshInFlight = null;
  renderCeoInbox();
 });
 ceoInboxState.refreshInFlight = promise;
 return promise;
}
function scheduleCeoInboxRefresh(delay = 220) {
 if (ceoInboxState.refreshTimer) clearTimeout(ceoInboxState.refreshTimer);
 ceoInboxState.refreshTimer = setTimeout(() => {
  ceoInboxState.refreshTimer = null;
  void refreshCeoInbox({ silent: true });
 }, delay);
}
function openCeoInboxDrawer() {
 if (typeof sharedStatesState !== 'undefined' && sharedStatesState.open) closeSharedStatesDrawer(false);
 const drawer = $('ceoInboxDrawer');
 const btn = $('openCeoInboxBtn');
 if (!drawer) return;
 ceoInboxState.open = true;
 syncCeoInboxText();
 drawer.hidden = false;
 requestAnimationFrame(() => { if (ceoInboxState.open) drawer.classList.add('is-open'); });
 if (btn) btn.setAttribute('aria-expanded', 'true');
 void refreshCeoInbox();
}
async function clearCeoInboxRespondItem(item, btn) {
 if (!item || typeof api !== 'function') return;
 const peerId = text(item.peer_id).trim();
 const roomId = text(item.room_id).trim() || (peerId ? 'direct:' + peerId : '');
 if (!roomId && !peerId) return;
 if (btn) btn.disabled = true;
 try {
  const viewerId = typeof ceoInboxViewerId === 'function' ? ceoInboxViewerId() : '';
  await api('/api/messages/clear-unanswered', {
   method: 'POST',
   body: JSON.stringify({
    scope: 'respond',
    room_id: roomId,
    from_peer_id: peerId,
    viewer_id: viewerId,
   }),
  });
  if (typeof refreshCeoInbox === 'function') await refreshCeoInbox({ silent: true });
 } catch {
  if (typeof showToast === 'function') showToast(t('회신 항목을 정리하지 못했습니다.', 'Could not dismiss respond item.'), 'warn');
 } finally {
  if (btn) btn.disabled = false;
 }
}
async function clearAllCeoInboxRespond(btn) {
 if (typeof api !== 'function' || ceoInboxState.clearAllInFlight) return;
 ceoInboxState.clearAllInFlight = true;
 if (btn) btn.disabled = true;
 try {
  const viewerId = typeof ceoInboxViewerId === 'function' ? ceoInboxViewerId() : '';
  const res = await api('/api/messages/clear-unanswered', {
   method: 'POST',
   body: JSON.stringify({
    scope: 'all_respond',
    viewer_id: viewerId,
   }),
  });
  if (typeof refreshCeoInbox === 'function') await refreshCeoInbox({ silent: true });
  if (typeof showToast === 'function') {
   const cleared = num(res && res.cleared);
   showToast(cleared > 0
    ? t('회신 항목 ' + cleared + '건을 확인 처리했습니다.', 'Cleared ' + cleared + ' respond item(s).')
    : t('확인 처리할 회신 항목이 없습니다.', 'No respond items to clear.'));
  }
 } catch {
  if (typeof showToast === 'function') showToast(t('회신 항목을 정리하지 못했습니다.', 'Could not clear respond items.'), 'warn');
 } finally {
  ceoInboxState.clearAllInFlight = false;
  if (btn) btn.disabled = false;
 }
}
function initCeoInbox() {
 syncCeoInboxText();
 renderCeoInbox();
 const btn = $('openCeoInboxBtn');
 if (btn) btn.addEventListener('click', () => {
  if (ceoInboxState.open) closeCeoInboxDrawer();
  else openCeoInboxDrawer();
 });
 const close = $('ceoInboxClose');
 if (close) close.addEventListener('click', () => closeCeoInboxDrawer());
 const clearAllBtn = $('ceoInboxClearAllRespondBtn');
 if (clearAllBtn) clearAllBtn.addEventListener('click', () => {
  if (typeof clearAllCeoInboxRespond === 'function') void clearAllCeoInboxRespond(clearAllBtn);
 });
 for (const tab of document.querySelectorAll('#ceoInboxTabs .ceo-inbox-tab')) {
  tab.addEventListener('click', () => {
   ceoInboxState.lane = tab.getAttribute('data-lane') || 'decide';
   renderCeoInbox();
  });
 }
 document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && ceoInboxState.open) closeCeoInboxDrawer();
 });
 scheduleCeoInboxRefresh(0);
}
initCeoInbox();
function updateUnreadBadge() {
 const badge = $('messengerUnread');
 const unreadCount = unreadForMe(displayed ? displayed.recent_messages : []).length;
 const pendingApprovals = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending').length;
 const count = unreadCount + pendingApprovals;
 if (badge) {
  badge.hidden = count === 0;
  badge.textContent = count > 99 ? '99+' : String(count);
  badge.title = pendingApprovals > 0
   ? t('안 읽은 메시지 ' + unreadCount + '건 · 승인 대기 ' + pendingApprovals + '건', unreadCount + ' unread · ' + pendingApprovals + ' pending approvals')
   : (unreadCount > 0 ? t('안 읽은 메시지 ' + unreadCount + '건', unreadCount + ' unread messages') : '');
 }
 const openBtn = $('openMessenger');
 if (openBtn) {
  openBtn.setAttribute('aria-label', count > 0
   ? t('대화방 열기 (확인 필요 ' + count + '건)', 'Open Chat Rooms (' + count + ' need attention)')
   : t('대화방 열기', 'Open Chat Rooms'));
 }
 syncOsAppBadge(count);
 if (typeof syncSimplePendingPill === 'function') syncSimplePendingPill();
}
async function markIncomingRead(messages) {
 const me = mePeer(); if (!me) return;
 const ids = messages.filter(m => m && !delivered(m) && linkEndpointId(m.to_id) === me.id && Number.isInteger(m.id) && !readAckInFlight.has(m.id)).map(m => m.id);
 if (!ids.length) return;
 for (const id of ids) readAckInFlight.add(id);
 try { await api('/api/messages/read',{method:'POST',body:JSON.stringify({ids})}); } catch {}
 finally { for (const id of ids) readAckInFlight.delete(id); }
}
const EXPLICIT_ROOM_TYPING_WINDOW_MS = 5 * 60 * 1000;
const INFERRED_ROOM_TYPING_WINDOW_MS = 45 * 1000;
function formatTypingElapsed(sinceMs) {
 if (!sinceMs) return '';
 const sec = Math.max(0, Math.floor((Date.now() - sinceMs) / 1000));
 if (sec < 3) return '';
 if (sec < 60) return t(sec + '초', sec + 's');
 const min = Math.floor(sec / 60), rem = sec % 60;
 return rem ? t(min + '분 ' + rem + '초', min + 'm ' + rem + 's') : t(min + '분', min + 'm');
}
function hubBotOptimisticWorking() {
 // Composer sends to HubBot land in the optimistic queue until the hub echoes the
 // real message. Treat that pending window as local "working" so the typing/work
 // bars react immediately and clear naturally on the next snapshot.
 if (typeof optimisticListForRoom !== 'function' || typeof optimisticMessages === 'undefined') return null;
 const pending = optimisticListForRoom(optimisticMessages, HUBBOT_ROOM_ID);
 if (!pending.length) return null;
 return { activity: 'working', activity_detail: t('입력 중…', 'Typing…'), activity_updated_at: Date.now() };
}
function roomTypingPeers(cfg, raw) {
 if (!cfg || cfg.type === 'history') return [];
 const now = Date.now(), allPeers = peers(), msgs = Array.isArray(raw) ? raw : [];
 const out = [];
 for (const memberId of cfg.members) {
  const bot = allPeers.find(p => p.id === memberId) || (text(memberId) === 'hubbot' ? (typeof peerOrHubBotById === 'function' ? peerOrHubBotById(memberId) : null) : null);
  if (!bot || !online(bot) || isHuman(bot) || isMuted(bot)) continue;
  let lastMeMs = 0, lastMeDelivered = false, lastBotMs = 0;
  for (const m of msgs) {
   if (!m) continue;
   const ms = Date.parse(m.sent_at) || 0;
   if (!ms) continue;
   const fromId = linkEndpointId(m.from_id), toId = linkEndpointId(m.to_id);
   if ((isMeSender(m.from_id) || cfg.type === 'peer_pair' || cfg.bot_relay) && fromId !== bot.id && toId === bot.id && ms >= lastMeMs) {
    lastMeMs = ms; lastMeDelivered = delivered(m);
   }
   if (fromId === bot.id && ms > lastBotMs) lastBotMs = ms;
  }
  const awaitingReply = lastMeMs > 0 && lastBotMs < lastMeMs;
  const ageSinceMe = lastMeMs > 0 ? (now - lastMeMs) : Infinity;
  const awaitingRecent = awaitingReply && ageSinceMe >= -5000 && ageSinceMe < INFERRED_ROOM_TYPING_WINDOW_MS;
  const awaitingExplicit = awaitingReply && ageSinceMe >= -5000 && ageSinceMe < EXPLICIT_ROOM_TYPING_WINDOW_MS;
  const act = peerActivity(bot);
  const actFresh = !act.since || (now - act.since) < EXPLICIT_ROOM_TYPING_WINDOW_MS;
  const actAfterBotReply = lastBotMs === 0 || (act.since && act.since > lastBotMs + 2000);
  const isQueueOnly = text(act.detail).trim() === '대기열 처리중';
  const showExplicit = act.explicit && actFresh && (awaitingExplicit || (cfg.type === 'direct' && actAfterBotReply && !isQueueOnly));
  let phase = '', label = '', since = 0;
  if (showExplicit && act.state === 'waiting') {
   phase = 'waiting';
   label = (act.detail && act.detail !== '승인/입력 대기' && act.detail !== '승인대기' && act.detail !== 'Awaiting approval') ? act.detail : t('승인 대기 중…', 'Awaiting approval…');
   since = act.since || lastMeMs;
  } else if (showExplicit && act.state === 'working') {
   phase = 'working';
   label = (act.detail && act.detail !== '작업중' && act.detail !== '응답 대기중' && act.detail !== 'Working' && act.detail !== 'Awaiting reply') ? act.detail : t('답변 작성 중…', 'Writing reply…');
   since = act.since || lastMeMs;
  } else if (!act.presence_reason && awaitingRecent && !lastMeDelivered) {
   phase = 'queued';
   label = t('메시지 전달 중…', 'Delivering message…');
   since = lastMeMs;
  } else if (!act.presence_reason && awaitingRecent && lastMeDelivered) {
   phase = 'thinking';
   label = t('답변 준비 중…', 'Preparing reply…');
   since = lastMeMs;
  }
  if (phase) out.push({bot,id:bot.id,name:peerLabel(bot),phase,label,since});
 }
 // Built-in HubBot emits the exact canonical typing entry shape every consumer reads
 // (syncTypingHost, makeTypingSidebarEl, workingBotsForRoom). Older hubs without
 // activity_updated_at fall back to "now" so the elapsed timer still starts cleanly.
 const hubRoom = text(cfg.id) === 'direct:hubbot' || (Array.isArray(cfg.members) && cfg.members.some(id => text(id) === 'hubbot'));
 let hbTyping = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 const hbOptimistic = hubRoom && (!hbTyping || hbTyping.activity !== 'working') && typeof hubBotOptimisticWorking === 'function' ? hubBotOptimisticWorking() : null;
 if (hbOptimistic && !(hbTyping && hbTyping.activity === 'working')) hbTyping = Object.assign({}, hbTyping || {}, hbOptimistic);
 if (hbTyping && !(hbTyping.activity === 'working')) hbTyping = null;
 // Same guard as !out.some((x) => x.id === 'hubbot'): never emit HubBot twice.
 if (hubRoom && hbTyping && !out.some(x => x.id === 'hubbot')) {
  const hbPeer = hubBotPeer(hbTyping);
  const hbStamp = hbTyping.activity_updated_at;
  const since = (typeof hbStamp === 'number' && hbStamp > 0) ? hbStamp : Date.now();
  out.push({ bot: hbPeer, id: 'hubbot', name: hbPeer.display_name || '허브봇', phase: 'working', label: hbTyping.activity_detail || t('입력 중…', 'Typing…'), since });
 }
 return out;
}
function makeTypingDots() {
 const dots = el('span','kt-typing-dots');
 dots.setAttribute('aria-hidden','true');
 dots.append(el('i'),el('i'),el('i'));
 return dots;
}
function makeTypingSidebarEl(typingList, isDirect) {
 if (!typingList || !typingList.length) return null;
 const first = typingList[0];
 const span = el('span','ktm-room-prev typing ' + first.phase);
 const txt = isDirect
  ? (first.phase === 'waiting' ? t('승인 대기 중…','Awaiting approval…') : (first.phase === 'queued' ? t('전달 중…','Delivering…') : t('답변 입력 중…','Typing reply…')))
  : (typingList.length === 1 ? t(first.name + ' 입력 중…', first.name + ' is typing…') : t(first.name + ' 외 ' + (typingList.length - 1) + '명 입력 중…', first.name + ' +' + (typingList.length - 1) + ' typing…'));
 span.append(makeTypingDots(), el('span','',txt));
 return span;
}
function sortedDirectBots(bots, roomIdx) {
 return bots.slice().sort((a,b) => {
  const oa = online(a) ? 0 : 1, ob = online(b) ? 0 : 1;
  if (oa !== ob) return oa - ob;
  const la = roomRawMessages(roomConfig('direct:' + a.id),roomIdx).slice(-1)[0], lb = roomRawMessages(roomConfig('direct:' + b.id),roomIdx).slice(-1)[0];
  return (Date.parse(lb && lb.sent_at) || 0) - (Date.parse(la && la.sent_at) || 0);
 });
}
function firstUnreadRoomId() {
 const me = mePeer(); if (!me) return '';
 const roomIdx = buildRoomIndex(messengerMessagePool());
 const candidates = [
  'all',
  ...customRooms.map(r => r.id),
  ...sortedDirectBots(botPeers(), roomIdx).map(b => 'direct:' + b.id),
 ];
 for (const rid of candidates) {
  if (unreadForMe(roomRawMessages(roomConfig(rid), roomIdx)).length > 0) return rid;
 }
 for (const m of unreadForMe(roomIdx.sorted)) {
  const rid = roomIdx.map.get(m);
  if (rid && (rid === 'all' || rid.startsWith('grp:') || rid.startsWith('task:') || rid.startsWith('direct:') || isObjectThreadRoomId(rid))) return rid;
 }
 return '';
}
const draftStore = createDraftStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.drafts');
let ktmDraftRoomId = '';
let ktmSidebarQuery = '';
let ktmSidebarFilter = 'all';
const roomUnreadDividerId = Object.create(null);
const roomUnreadDividerSnapshotted = new Set();
const optimisticMessages = Object.create(null);
let optimisticSeq = 0;
const ktmRoomSearchState = { open: false, query: '', index: 0, matchIds: [] };
function clearRoomUnreadDivider(roomId) {
 if (!roomId) return;
 delete roomUnreadDividerId[roomId];
 roomUnreadDividerSnapshotted.delete(roomId);
}
function syncRoomDraftOnSwitch(nextRoomId) {
 const input = $('ktmInput');
 if (!input) { ktmDraftRoomId = nextRoomId || ''; return; }
 if (ktmDraftRoomId === nextRoomId) return;
 if (ktmDraftRoomId && ktmDraftRoomId !== 'history') {
  draftStore.set(ktmDraftRoomId, input.value);
 }
 ktmDraftRoomId = nextRoomId || '';
 input.value = (ktmDraftRoomId && ktmDraftRoomId !== 'history') ? draftStore.get(ktmDraftRoomId) : '';
 updateKtmTargetSummary();
 if (typeof syncKtmInputHeight === 'function') syncKtmInputHeight();
}
function selectMessengerRoom(nextRoomId, opts = {}) {
 if (!nextRoomId) return;
 if (activeRoomId && activeRoomId !== nextRoomId) {
  clearRoomUnreadDivider(activeRoomId);
 }
 activeRoomId = nextRoomId;
 ktmRoomOpenNonce += 1;
 ktmUnansweredJumpState = {
  roomId: activeRoomId,
  ids: [],
  index: -1,
  hiddenNonce: -1,
  forceJumpOnHistoryLoad: Boolean(opts && opts.focusUnanswered),
 };
 if (opts && opts.explicitJump) {
  ktmUnansweredAutoJumpedNonce = ktmRoomOpenNonce;
 }
 syncRoomDraftOnSwitch(activeRoomId);
 ktmRoomSearchState.index = 0;
 hideGroupEditor();
 hideSummaryPanel();
 cancelInlineRename();
 closeMentionMenu();
 if (typeof closeSlashMenu === 'function') closeSlashMenu();
 if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(false);
 if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(false);
 if (typeof closeThreadDrawer === 'function') closeThreadDrawer(false);
 if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(false);
 if (typeof closeKtmGoalEditor === 'function') closeKtmGoalEditor(false);
 clearKtmReply();
 if (typeof renderKtmOutboxBar === 'function') renderKtmOutboxBar();
 if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
 renderMessenger(true);
 if (typeof renderKtmGoalBar === 'function') renderKtmGoalBar(activeRoomId);
 if (typeof updateKtmNextUnreadPill === 'function') updateKtmNextUnreadPill();
 if ($('voiceReviewDrawer') && $('voiceReviewDrawer').open) void loadVoiceTranscripts();
 const activeItem = $('ktmRoomList') && $('ktmRoomList').querySelector('.ktm-room-item.active');
 if (activeItem && typeof activeItem.scrollIntoView === 'function') activeItem.scrollIntoView({ block: 'nearest', inline: 'nearest' });
 if (!opts.skipFocus && roomConfig(activeRoomId).type !== 'history' && !isMobileViewport() && $('ktmInput')) $('ktmInput').focus();
}
function resetSidebarFilters() {
 ktmSidebarQuery = '';
 ktmSidebarFilter = 'all';
 if ($('ktmSidebarSearch')) $('ktmSidebarSearch').value = '';
 if ($('ktmSidebarSearchClear')) $('ktmSidebarSearchClear').hidden = true;
 if ($('ktmSidebarFilters')) {
  for (const b of $('ktmSidebarFilters').querySelectorAll('button[data-filter]')) {
   b.setAttribute('aria-pressed', String(b.dataset.filter === 'all'));
  }
 }
 renderMessengerSidebar();
}
if ($('ktmSidebarSearch')) {
 $('ktmSidebarSearch').addEventListener('input', () => {
  ktmSidebarQuery = $('ktmSidebarSearch').value;
  if ($('ktmSidebarSearchClear')) $('ktmSidebarSearchClear').hidden = !ktmSidebarQuery;
  renderMessengerSidebar();
 });
 $('ktmSidebarSearch').addEventListener('keydown', event => {
  if (event.key === 'Escape' && $('ktmSidebarSearch').value) {
   event.preventDefault();
   event.stopPropagation();
   ktmSidebarQuery = '';
   $('ktmSidebarSearch').value = '';
   if ($('ktmSidebarSearchClear')) $('ktmSidebarSearchClear').hidden = true;
   renderMessengerSidebar();
  }
 });
}
if ($('ktmSidebarSearchClear')) {
 $('ktmSidebarSearchClear').addEventListener('click', () => {
  ktmSidebarQuery = '';
  if ($('ktmSidebarSearch')) { $('ktmSidebarSearch').value = ''; $('ktmSidebarSearch').focus(); }
  $('ktmSidebarSearchClear').hidden = true;
  renderMessengerSidebar();
 });
}
if ($('ktmSidebarFilters')) {
 for (const btn of $('ktmSidebarFilters').querySelectorAll('button[data-filter]')) {
  btn.addEventListener('click', () => {
   ktmSidebarFilter = btn.dataset.filter || 'all';
   for (const b of $('ktmSidebarFilters').querySelectorAll('button[data-filter]')) {
    b.setAttribute('aria-pressed', String(b === btn));
   }
   renderMessengerSidebar();
  });
 }
}
const pinnedRoomsStore = createPinnedRoomsStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.pinnedRooms');
const bookmarksStore = createBookmarksStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.bookmarks');
const slashTemplatesStore = createSlashTemplatesStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.slashTemplates');
let chatDensity = 'comfortable';
try { chatDensity = normalizeChatDensity(localStorage.getItem('peers_bridge.chatDensity')); } catch {}
const ARCHIVED_GROUP_ROOMS_STORAGE_KEY = 'peers_bridge.archivedGroupRooms';
const MAX_ARCHIVED_GROUP_ROOM_IDS = 2000;
const ARCHIVED_GROUP_ROOM_ID_RE = /^grp:[A-Za-z0-9._-]{1,64}$/;
function normalizeArchivedGroupRoomIds(raw) {
 const seen = new Set(), ids = [];
 for (const item of (Array.isArray(raw) ? raw : [])) {
  if (ids.length >= MAX_ARCHIVED_GROUP_ROOM_IDS) break;
  const id = text(item).trim();
  if (!ARCHIVED_GROUP_ROOM_ID_RE.test(id) || seen.has(id)) continue;
  seen.add(id);
  ids.push(id);
 }
 return ids;
}
function loadArchivedGroupRoomIds() {
 try {
  const parsed = JSON.parse(localStorage.getItem(ARCHIVED_GROUP_ROOMS_STORAGE_KEY) || '[]');
  return normalizeArchivedGroupRoomIds(Array.isArray(parsed) ? parsed : (parsed && parsed.hidden_group_room_ids));
 } catch { return []; }
}
function saveArchivedGroupRoomIdsToStorage() {
 try { localStorage.setItem(ARCHIVED_GROUP_ROOMS_STORAGE_KEY, JSON.stringify(archivedGroupRoomIdsList())); } catch {}
}
function unpinArchivedGroupRooms(ids) {
 for (const id of (Array.isArray(ids) ? ids : [])) {
  if (pinnedRoomsStore.has(id)) pinnedRoomsStore.toggle(id);
 }
}
function archivedGroupRoomIdsList() {
 return [...archivedGroupRoomIds];
}
function archivedGroupRoomIdsKey(ids) {
 return (Array.isArray(ids) ? ids : []).join(',');
}
function setArchivedGroupRoomIds(rawIds) {
 const ids = normalizeArchivedGroupRoomIds(rawIds);
 const changed = archivedGroupRoomIdsKey(ids) !== archivedGroupRoomIdsKey(archivedGroupRoomIdsList());
 if (!changed) return false;
 archivedGroupRoomIds = new Set(ids);
 unpinArchivedGroupRooms(ids);
 saveArchivedGroupRoomIdsToStorage();
 return true;
}
function syncArchivedGroupRoomsFromPayload(payload) {
 return setArchivedGroupRoomIds(payload && Array.isArray(payload.hidden_group_room_ids) ? payload.hidden_group_room_ids : []);
}
function isGroupRoomArchived(roomId) {
 return typeof roomId === 'string' && ARCHIVED_GROUP_ROOM_ID_RE.test(roomId) && archivedGroupRoomIds.has(roomId);
}
function renderArchivedGroupRoomState() {
 renderMessengerSidebar();
 if (typeof syncGroupRoomArchiveHeaderBtn === 'function') syncGroupRoomArchiveHeaderBtn();
}
function saveArchivedGroupRoomPrefs(rawIds, options = {}) {
 archivedGroupRoomPrefsRevision += 1;
 setArchivedGroupRoomIds(rawIds);
 renderArchivedGroupRoomState();
 if (options.sync === false) return;
 const requestRevision = archivedGroupRoomPrefsRevision;
 api('/api/rooms/hidden', {
  method: 'PUT',
  body: JSON.stringify({ hidden_group_room_ids: archivedGroupRoomIdsList() }),
 }, generation).then(res => {
  if (requestRevision !== archivedGroupRoomPrefsRevision || !res || !res.ok) return;
  if (syncArchivedGroupRoomsFromPayload(res)) renderArchivedGroupRoomState();
 }).catch(error => {
  if (isHiddenTaskRoomsApiUnsupported(error)) return;
 });
}
function archiveGroupRoom(roomId) {
 const id = text(roomId).trim();
 if (!ARCHIVED_GROUP_ROOM_ID_RE.test(id)) return;
 if (pinnedRoomsStore.has(id)) pinnedRoomsStore.toggle(id);
 const ids = archivedGroupRoomIdsList();
 if (!ids.includes(id)) ids.push(id);
 saveArchivedGroupRoomPrefs(ids);
 showToast(t('그룹방을 보관했습니다.', 'Archived the group room.'), 'success');
}
function restoreArchivedGroupRoom(roomId) {
 const id = text(roomId).trim();
 if (!ARCHIVED_GROUP_ROOM_ID_RE.test(id) || !archivedGroupRoomIds.has(id)) return;
 saveArchivedGroupRoomPrefs(archivedGroupRoomIdsList().filter(existingId => existingId !== id));
 showToast(t('보관된 그룹방을 복원했습니다.', 'Restored the archived group room.'), 'success');
}
let archivedGroupRoomIds = new Set(loadArchivedGroupRoomIds());
let showArchivedGroupRooms = false;
let archivedGroupRoomPrefsRevision = 0;
unpinArchivedGroupRooms(archivedGroupRoomIdsList());
const HIDDEN_TASK_ROOMS_STORAGE_KEY = 'peers_bridge.hiddenTaskRooms';
function normalizeHiddenTaskRoomPrefs(raw) {
 const source = raw && typeof raw === 'object' ? raw : {};
 const seen = new Set(), hiddenRoomIds = [];
 for (const id of (Array.isArray(source.hidden_room_ids) ? source.hidden_room_ids : [])) {
  if (!isTaskRoomId(id) || seen.has(id)) continue;
  seen.add(id);
  hiddenRoomIds.push(id);
 }
 return { hidden_room_ids: hiddenRoomIds, auto_hide_completed: source.auto_hide_completed === true };
}
let hiddenTaskRoomPrefs = { hidden_room_ids: [], auto_hide_completed: false };
try { hiddenTaskRoomPrefs = normalizeHiddenTaskRoomPrefs(JSON.parse(localStorage.getItem(HIDDEN_TASK_ROOMS_STORAGE_KEY) || 'null')); } catch {}
let showHiddenCompletedTaskRooms = false;
let hiddenTaskRoomPrefsLoadedFor = '';
let hiddenTaskRoomPrefsRevision = 0;
function saveHiddenTaskRoomPrefsToStorage() {
 try { localStorage.setItem(HIDDEN_TASK_ROOMS_STORAGE_KEY, JSON.stringify(hiddenTaskRoomPrefs)); } catch {}
}
function isCompletedTaskRoom(roomOrCfg) {
 if (!roomOrCfg) return false;
 const roomId = typeof roomOrCfg === 'string' ? roomOrCfg : text(roomOrCfg.id);
 if (!isTaskRoomId(roomId)) return false;
 const task = (typeof roomOrCfg === 'object' && roomOrCfg.task) ? roomOrCfg.task : taskForRoomId(roomId);
 const status = text(task && task.status).trim();
 return status === 'done' || status === 'completed';
}
function isTaskRoomHiddenInSidebar(roomId, task) {
 if (!isTaskRoomHiddenCandidate(roomId, task)) return false;
 return hiddenTaskRoomPrefs.auto_hide_completed === true || hiddenTaskRoomPrefs.hidden_room_ids.includes(roomId);
}
function isTaskRoomHiddenCandidate(roomId, task) {
 return isCompletedTaskRoom(task ? { id: roomId, task } : roomId);
}
function isHiddenTaskRoomsApiUnsupported(error) {
 const status = Number(error && error.status);
 return status === 404 || status === 405 || status === 501;
}
function ensureHiddenTaskRoomPrefsLoaded() {
 if (!token || hiddenTaskRoomPrefsLoadedFor === token) return;
 hiddenTaskRoomPrefsLoadedFor = token;
 const epoch = generation, revision = hiddenTaskRoomPrefsRevision, archivedRevision = archivedGroupRoomPrefsRevision;
 api('/api/rooms/hidden', { method: 'GET' }, epoch).then(res => {
  if (epoch !== generation || revision !== hiddenTaskRoomPrefsRevision || !res || !res.ok) return;
  hiddenTaskRoomPrefs = normalizeHiddenTaskRoomPrefs(res);
  saveHiddenTaskRoomPrefsToStorage();
  if (archivedRevision === archivedGroupRoomPrefsRevision) syncArchivedGroupRoomsFromPayload(res);
  renderMessengerSidebar();
  syncTaskRoomHideHeaderBtn();
  if (typeof syncGroupRoomArchiveHeaderBtn === 'function') syncGroupRoomArchiveHeaderBtn();
 }).catch(error => {
  if (isHiddenTaskRoomsApiUnsupported(error)) return;
 });
}
function saveHiddenTaskRoomPrefs(next, options = {}) {
 hiddenTaskRoomPrefsRevision += 1;
 hiddenTaskRoomPrefs = normalizeHiddenTaskRoomPrefs({ ...hiddenTaskRoomPrefs, ...(next || {}) });
 saveHiddenTaskRoomPrefsToStorage();
 renderMessengerSidebar();
 syncTaskRoomHideHeaderBtn();
 const syncMode = options.sync === false ? 'none' : (options.sync || 'put');
 if (syncMode === 'none') return;
 if (syncMode === 'hide-completed') {
  const requestRevision = hiddenTaskRoomPrefsRevision;
  const archivedRevision = archivedGroupRoomPrefsRevision;
  api('/api/rooms/hide-completed', { method: 'POST', body: JSON.stringify({}) }, generation).then(res => {
   if (requestRevision !== hiddenTaskRoomPrefsRevision || !res || !res.ok) return;
   const mergedIds = hiddenTaskRoomPrefs.hidden_room_ids.slice();
   for (const id of (Array.isArray(res.hidden_room_ids) ? res.hidden_room_ids : [])) {
    if (isTaskRoomId(id) && !mergedIds.includes(id)) mergedIds.push(id);
   }
   hiddenTaskRoomPrefs = normalizeHiddenTaskRoomPrefs({
    hidden_room_ids: mergedIds,
    auto_hide_completed: typeof res.auto_hide_completed === 'boolean' ? res.auto_hide_completed : hiddenTaskRoomPrefs.auto_hide_completed,
   });
   hiddenTaskRoomPrefsRevision += 1;
   saveHiddenTaskRoomPrefsToStorage();
   if (archivedRevision === archivedGroupRoomPrefsRevision) syncArchivedGroupRoomsFromPayload(res);
   renderMessengerSidebar();
   syncTaskRoomHideHeaderBtn();
   if (typeof syncGroupRoomArchiveHeaderBtn === 'function') syncGroupRoomArchiveHeaderBtn();
  }).catch(() => {});
  return;
 }
 const archivedRevision = archivedGroupRoomPrefsRevision;
 api('/api/rooms/hidden', {
  method: 'PUT',
  body: JSON.stringify({
   hidden_room_ids: hiddenTaskRoomPrefs.hidden_room_ids,
   auto_hide_completed: hiddenTaskRoomPrefs.auto_hide_completed,
  }),
 }, generation).then(res => {
  if (!res || !res.ok) return;
  if (archivedRevision === archivedGroupRoomPrefsRevision && syncArchivedGroupRoomsFromPayload(res)) renderArchivedGroupRoomState();
 }).catch(error => {
  if (isHiddenTaskRoomsApiUnsupported(error)) return;
 });
}
function hideCompletedTaskRoom(roomId) {
 if (!isCompletedTaskRoom(roomId)) return;
 const ids = hiddenTaskRoomPrefs.hidden_room_ids.slice();
 if (!ids.includes(roomId)) ids.push(roomId);
 saveHiddenTaskRoomPrefs({ hidden_room_ids: ids });
 showToast(t('완료 업무방을 목록에서 숨겼습니다.', 'Hid the completed task room from the list.'), 'success');
}
function restoreCompletedTaskRoom(roomId) {
 if (!isCompletedTaskRoom(roomId)) return;
 const ids = new Set(hiddenTaskRoomPrefs.hidden_room_ids);
 for (const id of customRooms.map(r => r.id)) {
  if (id !== roomId && isCompletedTaskRoom(id)) ids.add(id);
 }
 ids.delete(roomId);
 saveHiddenTaskRoomPrefs({ auto_hide_completed: false, hidden_room_ids: [...ids] });
 showToast(t('완료 업무방을 목록에 다시 보이게 했습니다.', 'Restored the completed task room to the list.'), 'success');
}
function bulkHideCompletedTaskRooms(entries) {
 const ids = (Array.isArray(entries) ? entries : [])
  .filter(e => e && e.cfg && isCompletedTaskRoom(e.cfg.id))
  .map(e => e.cfg.id);
 if (!ids.length) return;
 const nextIds = hiddenTaskRoomPrefs.hidden_room_ids.slice();
 for (const id of ids) if (!nextIds.includes(id)) nextIds.push(id);
 saveHiddenTaskRoomPrefs({ hidden_room_ids: nextIds }, { sync: 'hide-completed' });
 showToast(t('완료 업무방 ' + ids.length + '개를 목록에서 숨겼습니다.', 'Hid ' + ids.length + ' completed task room(s).'), 'success');
}
function syncTaskRoomHideHeaderBtn(cfg) {
 const btn = $('ktmHideTaskRoomBtn');
 if (!btn) return;
 const roomCfg = cfg || (activeRoomId ? roomConfig(activeRoomId) : null);
 const completed = Boolean(roomCfg && isTaskRoomHiddenCandidate(roomCfg.id, roomCfg.task));
 btn.hidden = !completed;
 if (!completed) return;
 const hidden = isTaskRoomHiddenInSidebar(roomCfg.id, roomCfg.task);
 const label = hidden ? t('목록에 다시 보이기', 'Restore to list') : t('목록에서 숨기기', 'Hide from list');
 if (typeof setKubBtnLabel === 'function') setKubBtnLabel(btn, label);
 else setKtmBtnLabel(btn, label);
 btn.setAttribute('aria-label', label);
 btn.setAttribute('aria-pressed', String(hidden));
 btn.title = hidden
  ? t('완료 업무방 목록에 다시 보이기', 'Restore the completed task room to the list')
  : t('완료 업무방 목록에서 숨기기', 'Hide the completed task room from the list');
}
function syncGroupRoomArchiveHeaderBtn(cfg) {
 const btn = $('ktmArchiveGroupRoomBtn');
 if (!btn) return;
 const roomCfg = cfg || (activeRoomId ? roomConfig(activeRoomId) : null);
 const roomId = roomCfg ? text(roomCfg.id).trim() : '';
 const isInvitedGroupRoom = Boolean(roomCfg && roomCfg.type === 'group' && ARCHIVED_GROUP_ROOM_ID_RE.test(roomId));
 btn.hidden = !isInvitedGroupRoom;
 if (!isInvitedGroupRoom) return;
 const archived = isGroupRoomArchived(roomId);
 const label = archived ? t('보관 해제', 'Restore') : t('보관', 'Archive');
 if (typeof setKubBtnLabel === 'function') setKubBtnLabel(btn, label);
 else setKtmBtnLabel(btn, label);
 const actionLabel = archived
  ? t('보관된 그룹방을 활성 목록으로 복원', 'Restore the archived group room to the active list')
  : t('그룹방을 보관함으로 이동 (대화 기록은 유지)', 'Move this group room to the archive (history is kept)');
 btn.setAttribute('aria-label', actionLabel);
 btn.setAttribute('aria-pressed', String(archived));
 btn.title = actionLabel;
 btn.dataset.roomId = roomId;
}
// --- Task Room Review Controls (header chip + 1-tap 완료 확인) ---
function taskRoomStatusLabel(status) {
 const st = text(status).trim();
 if (st === 'review') return t('확인 대기', 'Review');
 if (st === 'in_progress') return t('진행 중', 'In progress');
 if (st === 'done' || st === 'completed') return t('완료', 'Done');
 return t('대기', 'Queued');
}
function removeTaskStatusChip() {
 const chips = $('ktmChips');
 const chip = chips ? chips.querySelector('[data-task-status-chip="1"]') : null;
 if (!chip) return;
 if (typeof chip.remove === 'function') chip.remove();
 else if (chip.parentNode) chip.parentNode.removeChild(chip);
}
function syncTaskHeaderReviewControls(roomId) {
 const rid = text(roomId || activeRoomId);
 const cfg = rid ? roomConfig(rid) : null;
 const isTask = Boolean(cfg && cfg.isTaskRoom && isTaskRoomId(rid));
 const taskId = isTask ? (cfg.taskId || taskIdFromRoomId(rid)) : 0;
 const task = isTask ? (cfg.task || taskForRoomId(rid)) : null;
 const status = text(task && task.status).trim() || 'queued';
 const isDoneTask = status === 'done' || status === 'completed';
 const confirmBtn = $('ktmConfirmTaskDoneBtn');
 if (confirmBtn) {
  const showConfirm = Boolean(isTask && taskId && task && !isDoneTask);
  confirmBtn.hidden = !showConfirm;
  confirmBtn.dataset.taskId = showConfirm ? String(taskId) : '';
  confirmBtn.classList.toggle('is-review', showConfirm && status === 'review');
  const confirmLbl = t('완료 확인', 'Confirm done');
  setKtmBtnLabel(confirmBtn, confirmLbl);
  const confirmTitle = showConfirm
   ? t('업무 #' + taskId + ' 완료 확인', 'Confirm Task #' + taskId + ' done')
   : t('완료 확인', 'Confirm done');
  confirmBtn.setAttribute('aria-label', confirmTitle);
  confirmBtn.title = confirmTitle;
 }
 const chips = $('ktmChips');
 if (!chips) return;
 if (!isTask || !task) {
  removeTaskStatusChip();
  return;
 }
 let chip = chips.querySelector('[data-task-status-chip="1"]');
 if (!chip) {
  chip = document.createElement('span');
  chip.setAttribute('data-task-status-chip', '1');
  chips.append(chip);
 }
 chip.className = 'ktm-chip ktm-chip-task-status st-' + status;
 chip.textContent = taskRoomStatusLabel(status);
 const chipTitle = t(
  '업무 #' + taskId + ' 상태: ' + taskRoomStatusLabel(status),
  'Task #' + taskId + ' status: ' + taskRoomStatusLabel(status)
 );
 chip.title = chipTitle;
 chip.setAttribute('aria-label', chipTitle);
}
async function confirmTaskDoneFromHeader() {
 const btn = $('ktmConfirmTaskDoneBtn');
 if (btn && btn.disabled) return;
 const taskId = num(btn && btn.dataset ? btn.dataset.taskId : 0) || taskIdFromRoomId(activeRoomId);
 if (!taskId) return;
 const roomId = 'task:' + taskId;
 if (btn) {
  btn.disabled = true;
  btn.setAttribute('aria-busy', 'true');
 }
 try {
  await api('/api/tasks/' + taskId, { method: 'PATCH', body: JSON.stringify({ status: 'done' }) });
  await refresh();
  if (hiddenTaskRoomPrefs.auto_hide_completed === true && isCompletedTaskRoom(roomId)) hideCompletedTaskRoom(roomId);
  else showToast(t('업무 #' + taskId + ' 완료를 확인했습니다.', 'Task #' + taskId + ' confirmed as done.'), 'success');
 } catch (error) {
  showToast((error && error.message) || t('완료 확인에 실패했습니다.', 'Could not confirm the task as done.'), 'error');
 } finally {
  if (btn) {
   btn.disabled = false;
   btn.removeAttribute('aria-busy');
  }
  syncTaskHeaderReviewControls(activeRoomId);
 }
}
// --- End Task Room Review Controls ---
function renderMessengerSidebar() {
 const me = mePeer(), bots = botPeers(), list = $('ktmRoomList');
 $('ktmMeBanner').hidden = !!me;
 const allMsgs = messengerMessagePool();
 const roomIdx = buildRoomIndex(allMsgs);
 const peerById = new Map(peers().map(p => [p.id, p]));
 const pendingApprovals = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 const pendingApprovalsByRoom = new Map();
 for (const ap of pendingApprovals) {
  const srcRoom = text(ap.source_room_id).trim();
  const reqId = text(ap.requester_id || ap.requester_peer_id || ap.from_id || '').trim();
  if (srcRoom) pendingApprovalsByRoom.set(srcRoom, (pendingApprovalsByRoom.get(srcRoom) || 0) + 1);
  if (reqId) {
   const directId = 'direct:' + reqId;
   if (directId !== srcRoom) pendingApprovalsByRoom.set(directId, (pendingApprovalsByRoom.get(directId) || 0) + 1);
  }
 }
 const peerRoomLatest = new Map();
 for (const [m, rid] of roomIdx.map.entries()) {
  if (!rid || !rid.startsWith('peer:')) continue;
  const ts = Date.parse(m.sent_at) || 0;
  const prev = peerRoomLatest.get(rid);
  if (!prev || ts > prev.ts || (ts === prev.ts && num(m.id) > num(prev.msg.id))) {
   peerRoomLatest.set(rid, {ts, msg: m});
  }
 }
 const peerRoomIds = [...peerRoomLatest.entries()]
  .sort((a, b) => (b[1].ts - a[1].ts) || a[0].localeCompare(b[0]))
  .map(([rid]) => rid);
 const taskRoomsRaw = customRooms.filter(r => isTaskRoomId(r.id));
 const invitedGroupRooms = customRooms.filter(r => !isTaskRoomId(r.id));
 const taskRoomSorted = taskRoomsRaw.slice().sort((a, b) => {
  const ta = taskForRoomId(a.id), tb = taskForRoomId(b.id);
  const da = ta && ta.status === 'done' ? 1 : 0, db = tb && tb.status === 'done' ? 1 : 0;
  if (da !== db) return da - db;
  const ma = roomRawMessages(roomConfig(a.id), roomIdx).slice(-1)[0];
  const mb = roomRawMessages(roomConfig(b.id), roomIdx).slice(-1)[0];
  const tsa = Math.max(Date.parse(ma && ma.sent_at) || 0, Date.parse(ta && (ta.updated_at || ta.created_at)) || 0);
  const tsb = Math.max(Date.parse(mb && mb.sent_at) || 0, Date.parse(tb && (tb.updated_at || tb.created_at)) || 0);
  if (tsb !== tsa) return tsb - tsa;
  return (taskIdFromRoomId(b.id) || 0) - (taskIdFromRoomId(a.id) || 0);
 });
 const draftKeysSig = draftStore.keys().join(',');
 const pinnedRoomIds = pinnedRoomsStore.list();
 const hbSidebar = hubBotSnapshot();
 const pinnedRoomSet = new Set(pinnedRoomIds);
 const sidebarSig = [
  activeRoomId,
  lang,
  ktmSidebarFilter,
  ktmSidebarQuery.trim().toLowerCase(),
  draftKeysSig,
  pinnedRoomIds.join(','),
  hiddenTaskRoomPrefs.hidden_room_ids.length,
  hiddenTaskRoomPrefs.hidden_room_ids.join(','),
  hiddenTaskRoomPrefs.auto_hide_completed ? 1 : 0,
  showHiddenCompletedTaskRooms ? 1 : 0,
  archivedGroupRoomIds.size,
  archivedGroupRoomIdsList().join(','),
  showArchivedGroupRooms ? 1 : 0,
  hubBotSidebarSignature(hbSidebar),
  pendingApprovals.map(a => text(a.id) + ':' + text(a.source_room_id) + ':' + text(a.requester_id)).join(','),
  me ? me.id : '',
  allMsgs.length,
  allMsgs[0] ? (text(allMsgs[0].id) + ':' + allMsgs[0].delivered) : '',
  allMsgs.filter(m => !delivered(m)).length,
  ...customRooms.map(r => r.id + ':' + r.name + ':' + (r.bot_relay ? 1 : 0) + ':' + r.members.join(',')),
  ...taskRoomSorted.map(r => {
   const tk = taskForRoomId(r.id);
   return r.id + ':' + (tk ? (tk.status + ':' + text(tk.title) + ':' + text(tk.latest_update).slice(0, 30)) : '');
  }),
  ...peerRoomIds.map(rid => rid + ':' + text(peerRoomLatest.get(rid) && peerRoomLatest.get(rid).msg && peerRoomLatest.get(rid).msg.id)),
  ...bots.map(b => {
   const a = peerActivity(b);
   return b.id + ':' + peerLabel(b) + ':' + (online(b) ? 1 : 0) + ':' + (b ? (b.backend_status || '') + ':' + (b.backend_error || '') : '') + ':' + (isMuted(b) ? 1 : 0) + ':' + (isNotifyMuted(b) ? 1 : 0) + ':' + Math.floor(Number(b.unanswered_count) || 0) + ':' + a.state + ':' + a.detail + ':' + text(b.avatar_character) + ':' + text(b.avatar_shape) + ':' + text(b.avatar_color);
  }),
 ].join('|');
 if (list.dataset.renderSig === sidebarSig) return;
 list.dataset.renderSig = sidebarSig;
 list.replaceChildren();
 const renderRoomRow = (entry, rowParent = list) => {
  const { cfg, avKind, avLabel, avColor, isOnline, unreadCnt, subtitle, lastTime, activityState, typingList, notifyMuted, bot, pendingApprovals: apCnt, hasDraft } = entry;
  const isArchivedGroupRow = isGroupRoomArchived(cfg.id);
  const isUserPinned = !isArchivedGroupRow && pinnedRoomSet.has(cfg.id);
  const canPin = cfg.id !== 'all' && cfg.id !== 'history';
  const rowWrap = el('div', 'ktm-room-row-wrap' + (entry.sidebarMuted ? ' ktm-room-hidden-completed' : '') + (isArchivedGroupRow ? ' ktm-room-archived-group' : ''));
  const btn = el('button','ktm-room-item' + (activeRoomId === cfg.id ? ' active' : '') + (isOnline === false ? ' offline' : ''));
  btn.type = 'button';
  btn.dataset.roomId = cfg.id;
  const sidebarSlimeState = (activityState === 'working' || activityState === 'waiting' || (typingList && typingList.length > 0)) ? 'busy' : undefined;
  const botAvEl = (cfg.type === 'direct' && bot && !isHuman(bot)) ? createBotAvatarEl(bot, 'md', sidebarSlimeState ? { state: sidebarSlimeState } : {}) : null;
  const av = el('div', 'ktm-room-av ' + avKind + (botAvEl ? ' has-bot-av' : ''), botAvEl ? null : avLabel);
  if (botAvEl) av.append(botAvEl);
  else if (avColor) { av.style.background = avColor; av.style.color = contrastTextForHex(avColor); }
  const isDegraded = Boolean(bot && peerDegraded(bot));
  if (isOnline !== null) av.append(el('i', isDegraded ? 'ktm-av-dot warn' : ('ktm-av-dot' + (isOnline ? '' : ' off'))));
  const info = el('div','ktm-room-info');
  const top = el('div','ktm-room-top');
  const nameWrap = el('span','ktm-room-name',cfg.name);
  if (entry.modeBadge) {
   nameWrap.append(document.createTextNode(' '), el('span','ktm-room-mode-pill',entry.modeBadge));
  }
  if (entry.liveWorkingDot) {
   const wd = el('span','ktm-room-working-dot');
   wd.setAttribute('aria-hidden','true');
   wd.title = t('허브봇 작업 중','HubBot is working');
   nameWrap.append(wd);
  }
  if (isUserPinned) {
   const pinInd = el('span', 'ktm-pin-ind', '📌');
   pinInd.title = t('고정된 대화방', 'Pinned room');
   nameWrap.prepend(pinInd, document.createTextNode(' '));
  }
  if (cfg.type !== 'direct' && cfg.type !== 'history' && cfg.type !== 'peer_pair') nameWrap.append(el('span','ktm-room-cnt',String(cfg.members.length)));
  if (cfg.isTaskRoom && cfg.task) {
   const sb = el('span','ktm-task-st-badge st-' + text(cfg.task.status || 'queued'), taskRoomStatusLabel(cfg.task.status));
   sb.title = taskStatusLabel(cfg.task.status);
   sb.setAttribute('aria-label', sb.title);
   nameWrap.append(document.createTextNode(' '), sb);
  }
  if (cfg.type === 'direct' && notifyMuted) {
   const nb = el('span','ktm-notify-badge','🔕');
   nb.title = t('알림 꺼짐','Alerts muted');
   nb.setAttribute('aria-label', nb.title);
   nameWrap.append(document.createTextNode(' '),nb);
  }
  if (cfg.type === 'group' && cfg.bot_relay) {
   nameWrap.append(document.createTextNode(' '),el('span','ktm-bot-relay-badge',t('봇 단톡','Bot Group')));
  }
  if (apCnt > 0) {
   const apBadge = el('span','ktm-approval-pill',t('승인 ' + apCnt,'Approve ' + apCnt));
   apBadge.title = t('승인 대기 요청 ' + apCnt + '건', apCnt + ' pending approvals');
   nameWrap.append(document.createTextNode(' '), apBadge);
  }
  if (entry.needsYouCount > 0) {
   const needsPill = el('span','ktm-hubbot-needs-pill',t('확인 ' + entry.needsYouCount,'Check ' + entry.needsYouCount));
   needsPill.title = t('허브봇 확인 필요 ' + entry.needsYouCount + '건', entry.needsYouCount + ' items need you');
   needsPill.setAttribute('aria-label', needsPill.title);
   nameWrap.append(document.createTextNode(' '), needsPill);
  }
  if (isDegraded) {
   const degPill = el('span','ktm-degraded-badge',t('API 끊김','API Degraded'));
   const degErr = peerBackendError(bot);
   degPill.title = degErr || t('로컬 봇 API 연결이 끊겼습니다','Local bot API is unreachable');
   degPill.setAttribute('aria-label', degPill.textContent + (degErr ? ': ' + degErr : ''));
   nameWrap.append(document.createTextNode(' '), degPill);
  } else if (activityState === 'working' || activityState === 'waiting') {
   nameWrap.append(document.createTextNode(' '),el('span','act-badge ' + activityState,activityState === 'waiting' ? t('승인대기','Waiting') : t('작업중','Working')));
  } else if (isOnline === false) {
   nameWrap.append(document.createTextNode(' '),el('span','ktm-off-badge',t('오프라인','OFF')));
  }
  if (bot) {
   const unansBadge = peerUnansweredBadge(bot);
   if (unansBadge) {
    unansBadge.classList.add('ktm-room-unans-badge');
    unansBadge.addEventListener('click', ev => {
     ev.stopPropagation();
     selectMessengerRoom(cfg.id, { focusUnanswered: true });
    });
    nameWrap.append(document.createTextNode(' '), unansBadge);
   }
  }
  if (hasDraft) {
   const db = el('span','ktm-draft-badge',t('임시저장','Draft'));
   db.title = t('작성 중인 초안 있음','Unsent draft saved');
   nameWrap.append(document.createTextNode(' '), db);
  }
  top.append(nameWrap,el('span','ktm-room-time',lastTime));
  const sub = el('div','ktm-room-sub');
  const typingSub = makeTypingSidebarEl(typingList, cfg.type === 'direct');
  sub.append(typingSub || el('span','ktm-room-prev',subtitle));
  if (unreadCnt > 0) sub.append(el('span','unread-dot',unreadCnt > 99 ? '99+' : String(unreadCnt)));
  info.append(top,sub);
  btn.append(av,info);
  btn.addEventListener('click',() => selectMessengerRoom(cfg.id));
  rowWrap.append(btn);
  const isCompletedTaskRow = isTaskRoomHiddenCandidate(cfg.id, cfg.task);
  const isHiddenCompletedTaskRow = isCompletedTaskRow && isTaskRoomHiddenInSidebar(cfg.id, cfg.task);
  if ((canPin && !isArchivedGroupRow) || (cfg.type === 'direct' && bot) || isCompletedTaskRow || isArchivedGroupRow) {
   const qActs = el('div', 'ktm-room-quick-acts');
   if (canPin && !isArchivedGroupRow) {
    const qPin = el('button', 'ktm-room-qbtn', '📌');
    qPin.type = 'button';
    qPin.setAttribute('aria-pressed', String(isUserPinned));
    const pinLbl = isUserPinned ? t(cfg.name + ' 고정 해제', 'Unpin ' + cfg.name) : t(cfg.name + ' 상단 고정', 'Pin ' + cfg.name);
    qPin.title = pinLbl;
    qPin.setAttribute('aria-label', pinLbl);
    qPin.addEventListener('click', ev => {
     ev.stopPropagation();
     const res = pinnedRoomsStore.toggle(cfg.id);
     renderMessengerSidebar();
     showToast(res.pinned ? t('📌 "' + cfg.name + '" 고정됨', '📌 Pinned "' + cfg.name + '"') : t('"' + cfg.name + '" 고정 해제됨', 'Unpinned "' + cfg.name + '"'), 'success');
    });
    qActs.append(qPin);
   }
   if (cfg.type === 'direct' && bot) {
    const qMute = el('button', 'ktm-room-qbtn', notifyMuted ? '🔕' : '🔔');
    qMute.type = 'button';
    qMute.setAttribute('aria-pressed', String(Boolean(notifyMuted)));
    const muteLbl = notifyMuted ? t(cfg.name + ' 알림 켜기', 'Unmute ' + cfg.name) : t(cfg.name + ' 알림 끄기', 'Mute ' + cfg.name);
    qMute.title = muteLbl;
    qMute.setAttribute('aria-label', muteLbl);
    qMute.addEventListener('click', ev => {
     ev.stopPropagation();
     void togglePeerNotifyMute(bot, qMute, 'ktmStatus');
    });
    qActs.append(qMute);
   }
   if (isArchivedGroupRow) {
    const qArchiveRestore = el('button', 'ktm-room-qbtn ktm-room-restore-btn', t('복원', 'Restore'));
    qArchiveRestore.type = 'button';
    qArchiveRestore.dataset.action = 'restore-group-room';
    const archiveRestoreLbl = t('보관된 그룹방 ' + cfg.name + ' 복원', 'Restore archived group room ' + cfg.name);
    qArchiveRestore.title = archiveRestoreLbl;
    qArchiveRestore.setAttribute('aria-label', archiveRestoreLbl);
    qArchiveRestore.addEventListener('click', ev => {
     ev.stopPropagation();
     restoreArchivedGroupRoom(cfg.id);
    });
    qActs.append(qArchiveRestore);
   }
   if (isCompletedTaskRow) {
    const qTaskVisibility = el('button', 'ktm-room-qbtn', isHiddenCompletedTaskRow ? '↩' : '🙈');
    qTaskVisibility.type = 'button';
    qTaskVisibility.dataset.action = isHiddenCompletedTaskRow ? 'restore-task-room' : 'hide-task-room';
    const taskVisibilityLbl = isHiddenCompletedTaskRow ? t('목록에 다시 보이기', 'Restore to list') : t('목록에서 숨기기', 'Hide from list');
    qTaskVisibility.title = isHiddenCompletedTaskRow
     ? t('완료 업무방 목록에 다시 보이기', 'Restore the completed task room to the list')
     : t('완료 업무방 목록에서 숨기기', 'Hide the completed task room from the list');
    qTaskVisibility.setAttribute('aria-label', taskVisibilityLbl);
    qTaskVisibility.setAttribute('aria-pressed', String(isHiddenCompletedTaskRow));
    qTaskVisibility.addEventListener('click', ev => {
     ev.stopPropagation();
     if (isHiddenCompletedTaskRow) restoreCompletedTaskRoom(cfg.id);
     else hideCompletedTaskRoom(cfg.id);
    });
    qActs.append(qTaskVisibility);
   }
   rowWrap.append(qActs);
  }
  rowParent.append(rowWrap);
 };

 const entries = [];
 const pushEntry = rawEntry => {
  const triage = computeRoomTriageScore({
   pendingApprovals: rawEntry.pendingApprovals || 0,
   unansweredCount: rawEntry.unansweredCount || 0,
   unreadCount: rawEntry.unreadCnt || 0,
   activity: rawEntry.activityState || '',
   isOnline: rawEntry.filterOnline === true,
  });
  entries.push({ ...rawEntry, triage });
 };

 // 0) Pinned built-in HubBot room (only when the connected hub provides snapshot.hubbot).
 if (hbSidebar) {
  const hbPeer = hubBotPeer(hbSidebar);
  const last = hbSidebar.last_message && typeof hbSidebar.last_message === 'object' ? hbSidebar.last_message : null;
  const working = hbSidebar.activity === 'working';
  const hbCfg = {id:HUBBOT_ROOM_ID,type:'direct',name:hbSidebar.display_name,members:['hubbot'],sendTargets:['hubbot']};
  const hbTypingList = roomTypingPeers(hbCfg, roomRawMessages(hbCfg, roomIdx));
  const hbPresence = deriveHubBotPresenceReason(hbSidebar);
  const hbSub = last && text(last.text).trim()
   ? clipText(last.text, 26)
   : (working && text(hbSidebar.activity_detail).trim()
    ? clipText(hbSidebar.activity_detail, 26)
    : (hbPresence
     ? clipText(presenceReasonLabel(hbPresence), 34)
     : (text(hbSidebar.summary).trim() || t('AI 비서 · 업무 배분과 진행 안내','AI assistant · task routing & guidance'))));
  pushEntry({
   id: HUBBOT_ROOM_ID, section: 'hub', cfg: {id:HUBBOT_ROOM_ID,type:'direct',name:hbSidebar.display_name,members:['hubbot'],sendTargets:['hubbot']},
   avKind: '', avLabel: '', avColor: '', isOnline: true, filterOnline: true, unreadCnt: 0, subtitle: hbSub,
   lastTime: last ? (localHourMinute(last.created_at) || relative(last.created_at)) : '',
   lastTs: last ? (Date.parse(last.created_at) || 0) : 0,
   activityState: working ? 'working' : '', typingList: hbTypingList, notifyMuted: false, bot: hbPeer,
   pendingApprovals: 0, unansweredCount: 0, hasDraft: draftStore.has(HUBBOT_ROOM_ID),
   modeBadge: hubBotModeLabel(hbSidebar), liveWorkingDot: working,
   needsYouCount: hubBotNeedsCount(hbSidebar),
   haystack: (hbSidebar.display_name + ' hubbot 허브봇 ' + hbSub).toLowerCase(),
  });
 }

 const memberActivity = memberIds => {
  let hasWorking = false;
  for (const id of memberIds) {
   const p = peerById.get(id);
   if (!p) continue;
   const st = peerActivity(p).state;
   if (st === 'waiting') return 'waiting';
   if (st === 'working') hasWorking = true;
  }
  return hasWorking ? 'working' : '';
 };

 // 1) All-bot broadcast room (전체 대화방)
 const allCfg = roomConfig('all'), allRaw = roomRawMessages(allCfg,roomIdx), allTimeline = groupRoomTimeline(allRaw,allCfg,roomIdx.map);
 const allLast = allTimeline[allTimeline.length - 1];
 const allUnread = unreadForMe(allRaw).length;
 const allTyping = roomTypingPeers(allCfg, allRaw);
 const onlineBotsCount = bots.filter(online).length;
 const allSub = allLast ? clipText(allLast.text,26) : t('전체 봇 동시 지시 · 온라인 ' + onlineBotsCount + '/' + bots.length, 'Broadcast to bots · ' + onlineBotsCount + '/' + bots.length + ' online');
 pushEntry({
  id: allCfg.id, section: 'pinned', cfg: allCfg, avKind: 'all-av', avLabel: '📢', avColor: '',
  isOnline: null, filterOnline: onlineBotsCount > 0, unreadCnt: allUnread, subtitle: allSub,
  lastTime: allLast ? (localHourMinute(allLast.sent_at) || relative(allLast.sent_at)) : '',
  lastTs: allLast ? (Date.parse(allLast.sent_at) || 0) : 0,
  activityState: '', typingList: allTyping, notifyMuted: false, bot: null,
  pendingApprovals: pendingApprovalsByRoom.get('all') || 0, unansweredCount: 0,
  hasDraft: draftStore.has('all'),
  haystack: (allCfg.name + ' all broadcast 전체 ' + allSub).toLowerCase(),
 });

 // 2) Complete conversation log (전체 대화기록)
 const histCfg = roomConfig('history'), histRaw = roomRawMessages(histCfg,roomIdx), histTimeline = groupRoomTimeline(histRaw,histCfg,roomIdx.map);
 const histLast = histTimeline[histTimeline.length - 1];
 const histSub = histLast ? clipText(histLast.text,26) : t('모든 방 통합 기록 (' + histRaw.length + '건)', 'Full archive (' + histRaw.length + ' msgs)');
 pushEntry({
  id: histCfg.id, section: 'pinned', cfg: histCfg, avKind: 'hist-av', avLabel: '🗂️', avColor: '',
  isOnline: null, filterOnline: false, unreadCnt: 0, subtitle: histSub,
  lastTime: histLast ? (localHourMinute(histLast.sent_at) || relative(histLast.sent_at)) : '',
  lastTs: histLast ? (Date.parse(histLast.sent_at) || 0) : 0,
  activityState: '', typingList: null, notifyMuted: false, bot: null,
  pendingApprovals: 0, unansweredCount: 0, hasDraft: false,
  haystack: (histCfg.name + ' history archive 기록 ' + histSub).toLowerCase(),
 });

 // 3a) Dedicated Task Topic Rooms (task:<id>)
 for (const tr of taskRoomSorted) {
  ensureRoomHistory(tr.id, {previewOnly: true});
  const cfg = roomConfig(tr.id), raw = roomRawMessages(cfg,roomIdx), tl = groupRoomTimeline(raw,cfg,roomIdx.map), last = tl[tl.length - 1];
  const unreadCnt = unreadForMe(raw).length;
  const trTyping = roomTypingPeers(cfg, raw);
  const taskSub = last
   ? clipText(last.text, 26)
   : (cfg.task && text(cfg.task.latest_update).trim()
     ? clipText(cfg.task.latest_update, 26)
     : (cfg.members.length ? cfg.members.map(id => displayName(id)).join(', ') : t('업무 전용 대화방','Task topic room')));
  const lastTime = last
   ? (localHourMinute(last.sent_at) || relative(last.sent_at))
   : (cfg.task ? relative(cfg.task.updated_at || cfg.task.created_at) : '');
  const lastTs = Math.max(Date.parse(last && last.sent_at) || 0, Date.parse(cfg.task && (cfg.task.updated_at || cfg.task.created_at)) || 0);
  const anyOnline = cfg.members.some(id => { const p = peerById.get(id); return p && online(p); });
  pushEntry({
   id: cfg.id, section: 'task', cfg, avKind: 'task-av', avLabel: '📋', avColor: '',
   isOnline: null, filterOnline: anyOnline, unreadCnt, subtitle: taskSub, lastTime, lastTs,
   activityState: memberActivity(cfg.members), typingList: trTyping, notifyMuted: false, bot: null,
   pendingApprovals: pendingApprovalsByRoom.get(cfg.id) || 0, unansweredCount: 0,
   hasDraft: draftStore.has(cfg.id),
   haystack: (cfg.name + ' ' + cfg.members.map(id => displayName(id)).join(' ') + ' ' + taskSub).toLowerCase(),
  });
 }

 // 3b) Custom invited group rooms
 for (const grp of invitedGroupRooms) {
  ensureRoomHistory(grp.id, {previewOnly: true});
  const cfg = roomConfig(grp.id), raw = roomRawMessages(cfg,roomIdx), tl = groupRoomTimeline(raw,cfg,roomIdx.map), last = tl[tl.length - 1];
  const unreadCnt = unreadForMe(raw).length;
  const grpTyping = roomTypingPeers(cfg, raw);
  const grpSub = last ? clipText(last.text,26) : cfg.members.map(id => displayName(id)).join(', ');
  const anyOnline = cfg.members.some(id => { const p = peerById.get(id); return p && online(p); });
  pushEntry({
   id: cfg.id, section: 'group', cfg, avKind: 'grp-av', avLabel: String(cfg.members.length), avColor: '',
   isOnline: null, filterOnline: anyOnline, unreadCnt, subtitle: grpSub,
   lastTime: last ? (localHourMinute(last.sent_at) || relative(last.sent_at)) : '',
   lastTs: last ? (Date.parse(last.sent_at) || 0) : 0,
   activityState: memberActivity(cfg.members), typingList: grpTyping, notifyMuted: false, bot: null,
   pendingApprovals: pendingApprovalsByRoom.get(cfg.id) || 0, unansweredCount: 0,
   hasDraft: draftStore.has(cfg.id),
   haystack: (cfg.name + ' ' + cfg.members.map(id => displayName(id)).join(' ') + ' ' + grpSub).toLowerCase(),
  });
 }

 // 4) Direct 1:1 bot rooms
 const sortedBots = sortedDirectBots(bots, roomIdx);
 for (const bot of sortedBots) {
  const cfg = roomConfig('direct:' + bot.id), raw = roomRawMessages(cfg,roomIdx), tl = groupRoomTimeline(raw,cfg,roomIdx.map), last = tl[tl.length - 1];
  const unreadCnt = unreadForMe(raw).length;
  const label = peerLabel(bot), color = colorForEndpoint(bot.id), act = peerActivity(bot);
  const directTyping = roomTypingPeers(cfg, raw);
  const isLive = online(bot);
  const sub = isMuted(bot) ? t('⏸ 일시정지됨 · 송수신 차단','⏸ Paused · traffic blocked') : (last ? clipText(last.text,26) : (act.state === 'working' || act.state === 'waiting' ? act.detail : (isLive ? t('온라인 · 1:1 지시 가능','Online · ready for 1:1') : t('오프라인 · 큐 대기','Offline · queued'))));
  const actState = isMuted(bot) ? 'waiting' : act.state;
  const unansCnt = Math.floor(Number(bot.unanswered_count) || 0);
  pushEntry({
   id: cfg.id, section: 'direct', cfg, avKind: '', avLabel: peerInitials(label), avColor: color,
   isOnline: isLive, filterOnline: isLive, unreadCnt, subtitle: sub,
   lastTime: last ? (localHourMinute(last.sent_at) || relative(last.sent_at)) : '',
   lastTs: last ? (Date.parse(last.sent_at) || 0) : 0,
   activityState: actState, typingList: directTyping, notifyMuted: isNotifyMuted(bot), bot,
   pendingApprovals: pendingApprovalsByRoom.get(cfg.id) || 0, unansweredCount: unansCnt,
   hasDraft: draftStore.has(cfg.id),
   haystack: (label + ' ' + text(bot.role) + ' ' + bot.id + ' ' + sub).toLowerCase(),
  });
 }

 // 5) Dedicated Bot-to-Bot pair rooms
 for (const rid of peerRoomIds) {
  const cfg = roomConfig(rid), raw = roomRawMessages(cfg,roomIdx), tl = groupRoomTimeline(raw,cfg,roomIdx.map), last = tl[tl.length - 1];
  const unreadCnt = unreadForMe(raw).length;
  const peerTyping = roomTypingPeers(cfg, raw);
  const sub = last ? (displayName(last.fromId, last.fromAlias) + ': ' + clipText(last.text, 22)) : t('봇 간 1:1 대화','Bot-to-Bot chat');
  const anyOnline = cfg.members.some(id => { const p = peerById.get(id); return p && online(p); });
  pushEntry({
   id: cfg.id, section: 'peer', cfg, avKind: 'peer-av', avLabel: '🤖', avColor: '',
   isOnline: null, filterOnline: anyOnline, unreadCnt, subtitle: sub,
   lastTime: last ? (localHourMinute(last.sent_at) || relative(last.sent_at)) : '',
   lastTs: last ? (Date.parse(last.sent_at) || 0) : 0,
   activityState: memberActivity(cfg.members), typingList: peerTyping, notifyMuted: false, bot: null,
   pendingApprovals: pendingApprovalsByRoom.get(cfg.id) || 0, unansweredCount: 0,
   hasDraft: draftStore.has(cfg.id),
   haystack: (cfg.name + ' ' + sub).toLowerCase(),
  });
 }

 lastMessengerRoomEntries = entries;
 if (typeof updateKtmNextUnreadPill === 'function') updateKtmNextUnreadPill();

 const q = ktmSidebarQuery.trim().toLowerCase();
 const matchesFilter = e => {
  if (q && !e.haystack.includes(q)) return false;
  if (ktmSidebarFilter === 'needs_you') return e.triage.needsYou;
  if (ktmSidebarFilter === 'unread') return e.unreadCnt > 0;
  if (ktmSidebarFilter === 'online') return e.filterOnline === true;
  return true;
 };
 const filteredEntries = entries.filter(matchesFilter);

 if (!filteredEntries.length) {
  const emptyBox = el('div', 'empty-state');
  emptyBox.append(el('p', 'empty', t('조건에 맞는 대화방이 없습니다.', 'No rooms match the current filter.')));
  const acts = el('div', 'empty-state-acts');
  if (q || ktmSidebarFilter !== 'all') {
   const resetBtn = el('button', 'empty-state-cta primary', t('필터 초기화', 'Reset filters'));
   resetBtn.type = 'button';
   resetBtn.addEventListener('click', resetSidebarFilters);
   acts.append(resetBtn);
  } else {
   const addBotBtn = el('button', 'empty-state-cta primary', t('+ 새 봇 연결', '+ Connect Bot'));
   addBotBtn.type = 'button';
   addBotBtn.addEventListener('click', () => { closeMessengerIfOpenForNav(); openRegisterModal('service'); });
   const guideBtn = el('button', 'empty-state-cta', t(I18N['onboarding.empty.setup_guide'].ko, I18N['onboarding.empty.setup_guide'].en));
   guideBtn.type = 'button';
   guideBtn.setAttribute('aria-label', t('설정 가이드 열기', 'Open Setup Guide'));
   guideBtn.addEventListener('click', () => { closeMessengerIfOpenForNav(); if (typeof openOnboardingDialog === 'function') openOnboardingDialog(1); });
   acts.append(addBotBtn, guideBtn);
  }
  emptyBox.append(acts);
  list.append(emptyBox);
  return;
 }

 const hoistedIds = new Set();
 const needsYouEntries = sortRoomsByTriage(filteredEntries.filter(e => e.triage.needsYou && (!isGroupRoomArchived(e.id) || (e.pendingApprovals || 0) > 0)));
 if ((ktmSidebarFilter === 'all' || ktmSidebarFilter === 'needs_you') && needsYouEntries.length) {
  const needsApproveRooms = needsYouEntries.filter(e => (e.pendingApprovals || 0) > 0 || e.activityState === 'waiting').length;
  const needsUnreadRooms = needsYouEntries.filter(e => (e.unreadCnt || 0) > 0).length;
  const needsBotReplyRooms = needsYouEntries.filter(e => (e.unansweredCount || 0) > 0).length;
  const needsPartsKo = [], needsPartsEn = [];
  if (needsApproveRooms > 0) { needsPartsKo.push('내 승인 ' + needsApproveRooms); needsPartsEn.push('Your approval ' + needsApproveRooms); }
  if (needsUnreadRooms > 0) { needsPartsKo.push('안 읽음 ' + needsUnreadRooms); needsPartsEn.push('Unread ' + needsUnreadRooms); }
  if (needsBotReplyRooms > 0) { needsPartsKo.push('봇 답장 대기 ' + needsBotReplyRooms); needsPartsEn.push('Awaiting bot ' + needsBotReplyRooms); }
  const needsSecEl = el('div', 'ktm-room-sec ktm-room-sec-triage');
  needsSecEl.append(el('span', 'ktm-room-sec-title', t('확인 필요 (' + needsYouEntries.length + ')', 'Needs You (' + needsYouEntries.length + ')')));
  if (needsPartsKo.length) needsSecEl.append(el('span', 'ktm-room-sec-sub', t(needsPartsKo.join(' · '), needsPartsEn.join(' · '))));
  list.append(needsSecEl);
  for (const e of needsYouEntries) {
   hoistedIds.add(e.id);
   renderRoomRow(e);
  }
 }

 if (ktmSidebarFilter === 'needs_you') return;
 const hubPinnedItems = filteredEntries.filter(e => e.section === 'hub');
 if (hubPinnedItems.length) {
  list.append(el('div','ktm-room-sec ktm-room-sec-hubbot',t('내장 AI 비서','Built-in AI Assistant')));
  for (const e of hubPinnedItems) { hoistedIds.add(e.id); renderRoomRow(e); }
 }
 if (ktmSidebarFilter === 'unread' || ktmSidebarFilter === 'online') {
  for (const e of sortRoomsByTriage(filteredEntries.filter(e => !isGroupRoomArchived(e.id)))) renderRoomRow(e);
  return;
 }

 const remainingAfterNeeds = filteredEntries.filter(e => !hoistedIds.has(e.id));
 const activePinnedRoomIds = pinnedRoomIds.filter(id => !isGroupRoomArchived(id));
 const partitioned = partitionSidebarRooms(remainingAfterNeeds, activePinnedRoomIds);
 for (const e of partitioned.systemPinned) renderRoomRow(e);
 if (partitioned.userPinned.length) {
  list.append(el('div', 'ktm-room-sec ktm-room-sec-pinned', t('📌 고정됨 (' + partitioned.userPinned.length + ')', '📌 Pinned (' + partitioned.userPinned.length + ')')));
  for (const e of partitioned.userPinned) {
   hoistedIds.add(e.id);
   renderRoomRow(e);
  }
 }
 const bySection = sec => filteredEntries.filter(e => e.section === sec && !hoistedIds.has(e.id));
 const taskItemsAll = bySection('task');
 const taskItems = taskItemsAll.filter(e => !isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task));
 const visibleCompletedTaskRooms = taskItems.filter(e => isTaskRoomHiddenCandidate(e.cfg.id, e.cfg.task));
 const hiddenCompletedTaskRooms = taskItemsAll.filter(e => isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task));
 if (taskItems.length || hiddenCompletedTaskRooms.length) {
  const taskSec = el('div','ktm-room-sec ktm-room-sec-task');
  taskSec.append(el('span','ktm-room-sec-title',t('📋 업무 주제방','📋 Task Topic Rooms')));
  const taskSecActs = el('div','ktm-task-room-sec-acts');
  if (visibleCompletedTaskRooms.length > 0) {
   const bulkHideBtn = el('button', 'ktm-task-room-chip', t('완료 숨기기 (' + visibleCompletedTaskRooms.length + ')', 'Hide done (' + visibleCompletedTaskRooms.length + ')'));
   bulkHideBtn.type = 'button';
   bulkHideBtn.id = 'ktmBulkHideCompletedBtn';
   const bulkHideLbl = t('보이는 완료 업무방 ' + visibleCompletedTaskRooms.length + '개를 목록에서 숨기기', 'Hide all ' + visibleCompletedTaskRooms.length + ' visible completed task rooms');
   bulkHideBtn.setAttribute('aria-label', bulkHideLbl);
   bulkHideBtn.title = bulkHideLbl;
   bulkHideBtn.addEventListener('click', () => bulkHideCompletedTaskRooms(visibleCompletedTaskRooms));
   taskSecActs.append(bulkHideBtn);
  }
  const autoHideBtn = el('button', 'ktm-task-room-chip', t('완료 자동숨김','Auto-hide done'));
  autoHideBtn.type = 'button';
  autoHideBtn.id = 'ktmAutoHideCompletedBtn';
  autoHideBtn.setAttribute('aria-pressed', String(hiddenTaskRoomPrefs.auto_hide_completed));
  const autoHideLbl = hiddenTaskRoomPrefs.auto_hide_completed
   ? t('완료 업무방 자동숨김 끄기', 'Turn off auto-hide for completed task rooms')
   : t('완료 업무방 자동숨김 켜기', 'Turn on auto-hide for completed task rooms');
  autoHideBtn.setAttribute('aria-label', autoHideLbl);
  autoHideBtn.title = autoHideLbl;
  autoHideBtn.addEventListener('click', () => {
   const nextAuto = !hiddenTaskRoomPrefs.auto_hide_completed;
   saveHiddenTaskRoomPrefs({ auto_hide_completed: nextAuto });
   showToast(nextAuto ? t('완료 업무방 자동숨김을 켰습니다.', 'Enabled auto-hide for completed task rooms.') : t('완료 업무방 자동숨김을 껐습니다.', 'Disabled auto-hide for completed task rooms.'), 'success');
  });
  taskSecActs.append(autoHideBtn);
  if (hiddenCompletedTaskRooms.length > 0) {
   const toggleHiddenBtn = el('button', 'ktm-task-room-chip', t('숨긴 완료방 (' + hiddenCompletedTaskRooms.length + ')', 'Hidden done (' + hiddenCompletedTaskRooms.length + ')'));
   toggleHiddenBtn.type = 'button';
   toggleHiddenBtn.id = 'ktmToggleHiddenCompletedBtn';
   toggleHiddenBtn.setAttribute('aria-expanded', String(showHiddenCompletedTaskRooms));
   toggleHiddenBtn.setAttribute('aria-controls', 'ktmHiddenCompletedTaskRooms');
   const toggleHiddenLbl = showHiddenCompletedTaskRooms
    ? t('숨긴 완료 업무방 목록 접기', 'Collapse hidden completed task rooms')
    : t('숨긴 완료 업무방 목록 펼치기', 'Expand hidden completed task rooms');
   toggleHiddenBtn.setAttribute('aria-label', toggleHiddenLbl);
   toggleHiddenBtn.title = toggleHiddenLbl;
   toggleHiddenBtn.addEventListener('click', () => {
    showHiddenCompletedTaskRooms = !showHiddenCompletedTaskRooms;
    renderMessengerSidebar();
   });
   taskSecActs.append(toggleHiddenBtn);
  }
  if (taskSecActs.childNodes.length) taskSec.append(taskSecActs);
  list.append(taskSec);
  for (const e of taskItems) renderRoomRow(e);
  if (showHiddenCompletedTaskRooms && hiddenCompletedTaskRooms.length) {
   const hiddenWrap = el('div', 'ktm-hidden-completed-task-rooms');
   hiddenWrap.id = 'ktmHiddenCompletedTaskRooms';
   const restoreAllBtn = el('button', 'ktm-task-room-chip primary', t('모두 다시 보이기', 'Restore all'));
   restoreAllBtn.type = 'button';
   restoreAllBtn.id = 'ktmRestoreAllCompletedBtn';
   const restoreAllLbl = t('숨긴 완료 업무방을 모두 목록에 다시 보이기', 'Restore all hidden completed task rooms to the list');
   restoreAllBtn.setAttribute('aria-label', restoreAllLbl);
   restoreAllBtn.title = restoreAllLbl;
   restoreAllBtn.addEventListener('click', () => {
    saveHiddenTaskRoomPrefs({ auto_hide_completed: false, hidden_room_ids: [] });
    showToast(t('숨긴 완료 업무방을 모두 다시 보이게 했습니다.', 'Restored all hidden completed task rooms.'), 'success');
   });
   hiddenWrap.append(restoreAllBtn);
   for (const e of hiddenCompletedTaskRooms) renderRoomRow({ ...e, sidebarMuted: true });
   list.append(hiddenWrap);
  }
 }
 const groupItemsAll = bySection('group');
 const visibleGroupItems = groupItemsAll.filter(e => !isGroupRoomArchived(e.cfg.id));
 const archivedGroupRooms = filteredEntries.filter(e => e.section === 'group' && isGroupRoomArchived(e.cfg.id));
 const archivedGroupUnreadCount = archivedGroupRooms.reduce((sum, e) => sum + Math.max(0, Number(e.unreadCnt) || 0), 0);
 if (visibleGroupItems.length || archivedGroupRooms.length) {
  const groupSec = el('div','ktm-room-sec ktm-room-sec-group');
  groupSec.append(el('span','ktm-room-sec-title',t('초대 그룹 대화방','Invited Group Rooms')));
  if (archivedGroupRooms.length) {
   const groupSecActs = el('div','ktm-task-room-sec-acts');
   const toggleArchivedBtn = el('button', 'ktm-task-room-chip');
   toggleArchivedBtn.type = 'button';
   toggleArchivedBtn.id = 'ktmToggleArchivedGroupsBtn';
   toggleArchivedBtn.setAttribute('aria-expanded', String(showArchivedGroupRooms));
   toggleArchivedBtn.setAttribute('aria-controls', 'ktmArchivedGroupRooms');
   toggleArchivedBtn.append(el('span', 'ktm-archived-toggle-label', t('보관된 그룹방 (' + archivedGroupRooms.length + ')', 'Archived groups (' + archivedGroupRooms.length + ')')));
   if (archivedGroupUnreadCount > 0) {
    const archivedUnreadBadge = el('span', 'ktm-archived-unread-badge', archivedGroupUnreadCount > 99 ? '99+' : String(archivedGroupUnreadCount));
    archivedUnreadBadge.title = t('보관된 그룹방의 안 읽은 메시지 ' + archivedGroupUnreadCount + '개', archivedGroupUnreadCount + ' unread messages in archived group rooms');
    archivedUnreadBadge.setAttribute('aria-label', archivedUnreadBadge.title);
    toggleArchivedBtn.append(archivedUnreadBadge);
   }
   const toggleArchivedLbl = showArchivedGroupRooms
    ? t('보관된 그룹방 목록 접기', 'Collapse archived group rooms')
    : t('보관된 그룹방 목록 펼치기', 'Expand archived group rooms');
   toggleArchivedBtn.setAttribute('aria-label', toggleArchivedLbl);
   toggleArchivedBtn.title = toggleArchivedLbl;
   toggleArchivedBtn.addEventListener('click', () => {
    showArchivedGroupRooms = !showArchivedGroupRooms;
    renderMessengerSidebar();
   });
   groupSecActs.append(toggleArchivedBtn);
   groupSec.append(groupSecActs);
  }
  list.append(groupSec);
  for (const e of visibleGroupItems) renderRoomRow(e);
  if (showArchivedGroupRooms && archivedGroupRooms.length) {
   const archivedWrap = el('div', 'ktm-archived-group-rooms');
   archivedWrap.id = 'ktmArchivedGroupRooms';
   for (const e of archivedGroupRooms) renderRoomRow({ ...e, sidebarMuted: true }, archivedWrap);
   list.append(archivedWrap);
  }
 }
 const directItems = sortRoomsByTriage(bySection('direct'));
 if (directItems.length || (!bots.length && !q)) {
  list.append(el('div','ktm-room-sec',t('개별 봇 1:1 대화방','Direct 1:1 Bot Chats')));
  if (!bots.length && !q) {
   const emptyBox = el('div', 'empty-state');
   emptyBox.append(el('p','empty',t('등록된 봇이 없습니다.','No registered bots yet.')));
   const acts = el('div', 'empty-state-acts');
   const addBtn = el('button', 'empty-state-cta primary', t('+ 새 봇 연결', '+ Connect Bot'));
   addBtn.type = 'button';
   addBtn.addEventListener('click', () => { closeMessengerIfOpenForNav(); openRegisterModal('service'); });
   const guideBtn = el('button', 'empty-state-cta', t(I18N['onboarding.empty.setup_guide'].ko, I18N['onboarding.empty.setup_guide'].en));
   guideBtn.type = 'button';
   guideBtn.setAttribute('aria-label', t('설정 가이드 열기', 'Open Setup Guide'));
   guideBtn.addEventListener('click', () => { closeMessengerIfOpenForNav(); if (typeof openOnboardingDialog === 'function') openOnboardingDialog(1); });
   acts.append(addBtn, guideBtn);
   emptyBox.append(acts);
   list.append(emptyBox);
  } else {
   for (const e of directItems) renderRoomRow(e);
  }
 }
 const peerItems = bySection('peer');
 if (peerItems.length) {
  list.append(el('div','ktm-room-sec',t('🤖 봇끼리 대화','🤖 Bot-to-Bot')));
  for (const e of peerItems) renderRoomRow(e);
 }
}
function syncDensityBtnUi() {
 const log = $('ktmLog'), btn = $('ktmDensityBtn');
 const isCompact = chatDensity === 'compact';
 if (log) log.classList.toggle('density-compact', isCompact);
 if (btn) {
  btn.setAttribute('aria-pressed', String(isCompact));
  const lbl = isCompact ? t('여유 모드로 전환', 'Switch to Comfortable density') : t('컴팩트 모드로 전환', 'Switch to Compact density');
  btn.setAttribute('aria-label', lbl);
  btn.title = lbl;
 }
}
function syncBookmarksHeaderUi(roomId = activeRoomId) {
 const btn = $('ktmBookmarksBtn');
 if (!btn) return;
 const cnt = bookmarksStore.count(roomId);
 const cntEl = btn.querySelector('.ktm-btn-cnt');
 if (cntEl) {
  cntEl.textContent = cnt > 0 ? String(cnt) : '';
  cntEl.hidden = cnt <= 0;
 }
 const lbl = cnt > 0 ? t('저장된 메시지 보기 (' + cnt + ')', 'View saved messages (' + cnt + ')') : t('저장된 메시지 보기', 'View saved messages');
 btn.setAttribute('aria-label', lbl);
 btn.title = lbl;
}
function closeBookmarksPopover(restoreFocus = false) {
 const pop = $('ktmBookmarksPopover'), btn = $('ktmBookmarksBtn');
 if (pop) pop.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus) btn.focus();
 }
}
function renderBookmarksPopover(roomId = activeRoomId) {
 const body = $('ktmBookmarksPopList');
 if (!body) return;
 body.replaceChildren();
 const list = bookmarksStore.list(roomId);
 if (!list.length) {
  body.append(el('p', 'empty', t('이 대화방에 북마크한 메시지가 없습니다. 메시지에 마우스를 올려 ⭐ 버튼을 눌러보세요.', 'No bookmarked messages in this room yet. Hover a message and click ⭐ to save it.')));
  return;
 }
 for (const bm of list) {
  const row = el('div', 'ktm-bm-row');
  const jumpBtn = el('button', 'ktm-bm-jump');
  jumpBtn.type = 'button';
  jumpBtn.append(
   el('span', 'ktm-bm-meta', (bm.senderName || t('메시지', 'Message')) + (bm.sentAt ? ' · ' + (localHourMinute(bm.sentAt) || relative(bm.sentAt)) : '')),
   el('span', 'ktm-bm-text', bm.text || ('#' + bm.id))
  );
  jumpBtn.addEventListener('click', () => {
   closeBookmarksPopover(false);
   jumpToMessageBubble(bm.id);
  });
  const rmBtn = el('button', 'ktm-bm-rm', '×');
  rmBtn.type = 'button';
  rmBtn.setAttribute('aria-label', t('북마크 삭제', 'Remove bookmark'));
  rmBtn.addEventListener('click', ev => {
   ev.stopPropagation();
   bookmarksStore.remove(roomId, bm.id);
   renderBookmarksPopover(roomId);
   syncBookmarksHeaderUi(roomId);
   renderMessengerMain(false, true);
  });
  row.append(jumpBtn, rmBtn);
  body.append(row);
 }
}
function syncMessengerHeaderActions(cfg, directPeer, isHistory, isPeerPair) {
 if (typeof syncTaskRoomHideHeaderBtn === 'function') syncTaskRoomHideHeaderBtn(cfg);
 if (typeof syncGroupRoomArchiveHeaderBtn === 'function') syncGroupRoomArchiveHeaderBtn(cfg);
 if (typeof syncTaskHeaderReviewControls === 'function') syncTaskHeaderReviewControls(cfg && cfg.id);
 const readHubBotRoom = typeof isHubBotRoom === 'function' ? Boolean(isHubBotRoom(cfg.id)) : false;
 const readHubBotSnapshot = () => (typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null);
 const taskBoardBtn = $('ktmTaskBoardBtn');
 if (taskBoardBtn) {
  const showTaskBtn = Boolean(cfg.isTaskRoom && cfg.taskId);
  taskBoardBtn.hidden = !showTaskBtn;
  if (showTaskBtn) {
   const stLbl = cfg.task ? taskStatusLabel(cfg.task.status) : '';
   const taskTxt = t('업무 #' + cfg.taskId, 'Task #' + cfg.taskId) + (stLbl ? ' · ' + stLbl : '');
   setKtmBtnLabel(taskBoardBtn, taskTxt);
   const taskTitle = t('업무 현황판에서 업무 #' + cfg.taskId + ' 보기', 'Open Task #' + cfg.taskId + ' on the Task Board');
   taskBoardBtn.setAttribute('aria-label', taskTitle);
   taskBoardBtn.title = taskTitle;
  }
 }
 const inviteBtn = $('ktmInviteBtn');
 if (inviteBtn) {
  inviteBtn.hidden = cfg.type === 'all' || cfg.type === 'object_thread' || isHistory;
  const inviteTxt = (cfg.type === 'direct' || isPeerPair) ? t('그룹 초대', 'Invite to Group') : t('멤버 편집', 'Edit Members');
  setKtmBtnLabel(inviteBtn, inviteTxt);
  inviteBtn.setAttribute('aria-label', inviteTxt);
  inviteBtn.title = inviteTxt;
 }
 const splitTopicBtn = $('ktmSplitTopicBtn');
 if (splitTopicBtn) {
  const showSplitTopic = Boolean(cfg && !isHistory && !cfg.isTaskRoom && (cfg.type === 'direct' || cfg.type === 'group' || cfg.type === 'all' || cfg.type === 'peer_pair'));
  splitTopicBtn.hidden = !showSplitTopic;
  const splitLbl = t('주제 분리', 'Split Topic');
  const splitTitle = t('업무 주제로 분리', 'Split to Topic Room');
  setKtmBtnLabel(splitTopicBtn, splitLbl);
  splitTopicBtn.setAttribute('aria-label', splitTitle);
  splitTopicBtn.title = splitTitle;
 }
 $('ktmDeleteRoomBtn').hidden = cfg.type !== 'group' || Boolean(cfg.isTaskRoom && cfg.task);
 const autoReadBtn = $('ktmAutoReadBtn');
 if (autoReadBtn) {
  autoReadBtn.hidden = isHistory;
  syncAutoReadBtnUi();
 }
 const sumBtn = $('ktmSummarizeBtn');
 if (sumBtn) sumBtn.hidden = !(cfg.type === 'group' || cfg.type === 'all');
 const ktmMuteBtn = $('ktmMuteBtn');
 const ktmNotifyBtn = $('ktmNotifyBtn');
 const ktmCallBtn = $('ktmCallBtn');
 if (ktmNotifyBtn) {
  const showNotify = !!(cfg.type === 'direct' && directPeer && !isHuman(directPeer));
  ktmNotifyBtn.hidden = !showNotify;
  if (showNotify) {
   const notifyMuted = isNotifyMuted(directPeer);
   setKtmBtnIconSwap(ktmNotifyBtn, !notifyMuted);
   setKtmBtnLabel(ktmNotifyBtn, notifyMuted ? t('알림 꺼짐', 'Muted') : t('알림', 'Alerts'));
   ktmNotifyBtn.setAttribute('aria-pressed', String(notifyMuted));
   ktmNotifyBtn.classList.toggle('is-muted', notifyMuted);
   const notifyTitle = notifyMuted
    ? t('이 봇의 알림 켜기 (현재 알림 꺼짐 · 대화·작업은 계속 유지)', 'Enable alerts for this bot (currently muted · chat & work continue)')
    : t('이 봇의 알림 끄기 (대화·작업은 계속 유지)', 'Mute alerts for this bot (chat & work continue)');
   ktmNotifyBtn.setAttribute('aria-label', notifyTitle);
   ktmNotifyBtn.title = notifyTitle;
  }
 }
 if (ktmCallBtn) {
  const hbRoom = readHubBotRoom;
  const hbMode = hbRoom ? text((readHubBotSnapshot() || {}).mode) : '';
  const showCall = !!(cfg.type === 'direct' && directPeer && !isHuman(directPeer)) && (!hbRoom || hbMode === 'autonomous');
  ktmCallBtn.hidden = !showCall;
  if (showCall) {
   const isCallingThis = Boolean(voiceCallState.active && voiceCallState.peerId === directPeer.id);
   setKtmBtnLabel(ktmCallBtn, isCallingThis ? t('통화중', 'In Call') : t('통화', 'Call'));
   ktmCallBtn.classList.toggle('calling', isCallingThis);
   ktmCallBtn.setAttribute('aria-pressed', String(isCallingThis));
   const callTitle = t(
    peerLabel(directPeer) + ' 봇과 실시간 음성 통화' + (directPeer.effective_voice_label ? ' · ' + directPeer.effective_voice_label : ''),
    'Start voice call with ' + peerLabel(directPeer) + (directPeer.effective_voice_label ? ' · ' + directPeer.effective_voice_label : '')
   );
   ktmCallBtn.setAttribute('aria-label', callTitle);
   ktmCallBtn.title = callTitle;
  }
 }
 if (ktmMuteBtn) {
  const showDirectMute = !!(directPeer && !isHuman(directPeer));
  ktmMuteBtn.hidden = !showDirectMute;
  if (showDirectMute) {
   const muted = isMuted(directPeer);
   setKtmBtnIconSwap(ktmMuteBtn, !muted);
   setKtmBtnLabel(ktmMuteBtn, muted ? t('재개', 'Resume') : t('일시정지', 'Pause'));
   ktmMuteBtn.classList.toggle('mute-active', muted);
   ktmMuteBtn.classList.toggle('muted-on', muted);
   ktmMuteBtn.setAttribute('aria-pressed', String(muted));
   const muteLbl = muted ? t('이 봇 송수신 재개', 'Resume this bot') : t('이 봇 송수신 일시정지', 'Pause this bot');
   ktmMuteBtn.setAttribute('aria-label', muteLbl);
  }
 }
 if (typeof applyHubBotHeaderVisibility === 'function') applyHubBotHeaderVisibility(readHubBotRoom ? readHubBotSnapshot() : null);
}
function renderMessengerRoomBanners(cfg, directPeer, isDirectWebSvc) {
 const mutedBanner = $('ktmMutedBanner');
 const offBanner = $('ktmOfflineSvcBanner');
 if (mutedBanner) {
  const showMuted = !!(directPeer && isMuted(directPeer));
  mutedBanner.hidden = !showMuted;
  if (showMuted) {
   $('ktmMutedText').textContent = t('⏸ ' + peerLabel(directPeer) + ' 이(가) 일시정지 상태입니다. 모든 송수신이 차단되어 있습니다.', '⏸ ' + peerLabel(directPeer) + ' is paused. All incoming and outgoing messages are blocked.');
   setKubBtnLabel('ktmMutedResumeBtn', t('지금 재개','Resume now'));
  }
 }
 if (offBanner) {
  const showOffSvc = !!(isDirectWebSvc && !online(directPeer));
  offBanner.hidden = !showOffSvc;
  if (showOffSvc) {
   $('ktmOfflineSvcText').textContent = t('이 봇은 아직 연결 설정이 완료되지 않았습니다', 'This bot is not connected yet');
   setKubBtnLabel('ktmOfflineSvcGuide', t('설정 마법사 열기', 'Open Setup Wizard'));
  }
 }
}
function renderMessengerMain(scrollToBottom = false, preserveScroll = false) {
 const cfg = roomConfig(activeRoomId), log = $('ktmLog'), chips = $('ktmChips');
 const hbRoom = isHubBotRoom(cfg.id) ? hubBotSnapshot() : null;
 syncDensityBtnUi();
 syncSoundBtnUi();
 syncBookmarksHeaderUi(cfg.id);
 const isHistory = cfg.type === 'history', isGroup = cfg.type === 'group', isPeerPair = cfg.type === 'peer_pair';
 if (renamingGroupId && renamingGroupId !== cfg.id) cancelInlineRename();
 const isRenamingThis = isGroup && renamingGroupId === cfg.id;
 const titleEl = $('ktmRoomTitle');
 titleEl.textContent = hbRoom ? hbRoom.display_name : cfg.name;
 titleEl.hidden = isRenamingThis;
 titleEl.classList.toggle('editable', isGroup);
 titleEl.title = isGroup ? t('클릭하여 방 이름 변경', 'Click to rename room') : '';
 const relayBadge = $('ktmBotRelayBadge');
 if (relayBadge) {
  relayBadge.hidden = !(isGroup && cfg.bot_relay) || isRenamingThis;
  relayBadge.textContent = t('봇 단톡', 'Bot Group');
 }
 const objectJumpBtn = $('ktmObjectJumpBtn');
 if (objectJumpBtn) {
  const isObjectRoom = cfg.type === 'object_thread' && cfg.objectThread;
  objectJumpBtn.hidden = !isObjectRoom;
  if (isObjectRoom) {
   const kindLabel = objectThreadKindLabel(cfg.objectKind);
   const labelEl = objectJumpBtn.querySelector('.ktm-btn-lbl');
   if (labelEl) labelEl.textContent = kindLabel;
   const jumpLabel = cfg.objectKind === 'schedule' ? t('일정으로 돌아가기', 'Back to schedule') : t('승인으로 돌아가기', 'Back to approval');
   objectJumpBtn.setAttribute('aria-label', jumpLabel);
   objectJumpBtn.title = jumpLabel;
   objectJumpBtn.onclick = event => {
    event.preventDefault();
    event.stopPropagation();
    jumpBackToObjectThreadSource(cfg);
   };
  } else {
   objectJumpBtn.onclick = null;
  }
 }
 $('ktmRenameBtn').hidden = !isGroup || isRenamingThis;
 $('ktmRenameForm').hidden = !isRenamingThis;
 chips.replaceChildren();
 if (hbRoom) renderHubBotChips(chips, hbRoom);
 else {
 for (const id of cfg.members) {
  const peer = peers().find(p => p.id === id), isLive = peer ? online(peer) : false, muted = isMuted(peer), isDeg = peerDegraded(peer), act = peer ? peerActivity(peer) : {state:'idle'};
  if (isDeg) {
   const degChip = el('span', 'ktm-chip ktm-degraded-chip');
   const dot = el('i');
   dot.style.background = 'var(--amber)';
   const degErr = peerBackendError(peer);
   degChip.append(dot, createKubaiIcon('alert', { size: 'sm' }), document.createTextNode(displayName(id) + ' · ' + t('API 끊김', 'API Degraded')));
   degChip.title = degErr || t('로컬 봇 API 연결이 끊겼습니다', 'Local bot API is unreachable');
   chips.append(degChip);
   continue;
  }
  const chip = el('span','ktm-chip' + (isLive && !muted ? '' : ' off'));
  const dot = el('i'); dot.style.background = muted ? 'var(--amber)' : (act.state === 'waiting' ? 'var(--amber)' : (act.state === 'working' ? 'var(--cyan)' : (isLive ? 'var(--live-dot)' : 'var(--dead-dot)')));
  const chipPresence = act.presence_reason ? text(act.detail).trim() : '';
  chip.append(dot,document.createTextNode(displayName(id) + (muted ? t(' · ⏸ 일시정지',' · ⏸ Paused') : (act.state === 'working' ? t(' · 작업중',' · Working') : (act.state === 'waiting' ? t(' · 승인대기',' · Waiting') : (chipPresence ? ' · ' + chipPresence : ''))))));
  chips.append(chip);
 }
 }
 $('ktmScopeWrap').hidden = cfg.type !== 'all';
 for (const b of $('ktmScopeWrap').querySelectorAll('button')) b.setAttribute('aria-pressed',String(b.dataset.scope === allRoomScope));
 if (cfg.type !== 'group' && cfg.type !== 'all') hideSummaryPanel();
 else if ($('ktmSummaryPanel') && !$('ktmSummaryPanel').hidden) refreshSummaryPreview();
 const directPeer = cfg.type === 'direct' && cfg.members.length === 1
  ? (peers().find(p => p.id === cfg.members[0]) || peerOrHubBotById(cfg.members[0]))
  : null;
 const isDirectWebSvc = !!(directPeer && directPeer.service_config && directPeer.service_config.adapter === 'web');
 if (typeof syncKtmRoomAvatarBtn === 'function') syncKtmRoomAvatarBtn(directPeer, isRenamingThis);
 syncMessengerHeaderActions(cfg, directPeer, isHistory, isPeerPair);
 renderMessengerRoomBanners(cfg, directPeer, isDirectWebSvc);
 renderMessengerWorkBar(cfg);
 $('ktmForm').hidden = isHistory;
 $('ktmHistoryFoot').hidden = !isHistory;
 if (!isHistory) {
  const me = mePeer();
  $('ktmSenderTag').textContent = me ? t('보내는 사람: 나 (' + text(me.alias) + ')', 'Sender: Me (' + text(me.alias) + ')') : t('보내는 사람: Dashboard (답장 불가 — 좌측에서 "나" 등록)', 'Sender: Dashboard (no replies — register "Me" on the left)');
  $('ktmInput').placeholder = cfg.type === 'direct' ? t('메시지 입력… (Enter 전송 · Shift+Enter 줄바꿈)', 'Type a message… (Enter to send · Shift+Enter newline)') : t('메시지 입력… (@이름 으로 대상 지정 · Enter 전송 · Shift+Enter 줄바꿈)', 'Type a message… (@name to target · Enter to send · Shift+Enter newline)');
  updateKtmTargetSummary(cfg);
 }
 ensureRoomHistory(cfg.id);
 const histMeta = roomHistoryMeta.get(cfg.id);
 const histTopState = histMeta && histMeta.fullLoaded
  ? (histMeta.loadingMore ? 'loading' : (histMeta.hasMore ? 'more' : ((histMeta.pagesLoaded || 1) > 1 ? 'start' : 'none')))
  : 'none';
 const roomIdx = buildRoomIndex(messengerMessagePool(cfg.id));
 const raw = roomRawMessages(cfg,roomIdx);
 if (directPeer && online(directPeer) && directPeer.backend_status === 'ok') {
  roomDeliveryFailState.delete(cfg.id);
 } else if (directPeer && directPeer.backend_status !== 'ok' && !roomDeliveryFailState.has(cfg.id) && Array.isArray(raw) && raw.length) {
  let latestBotMsg = null;
  for (let i = raw.length - 1; i >= 0; i--) {
   const m = raw[i];
   if (m && m.from_id === directPeer.id) { latestBotMsg = m; break; }
  }
  if (latestBotMsg && isDeliveryFailureText(latestBotMsg.text)) {
   const msgTs = Date.parse(latestBotMsg.sent_at || '');
   if (!Number.isFinite(msgTs) || (Date.now() - msgTs) < 15 * 60 * 1000) {
    recordRoomDeliveryFailure(cfg.id, text(latestBotMsg.text).trim(), directPeer.id);
   }
  }
 }
 const degBanner = $('ktmDegradedBanner');
 if (degBanner) {
  const failEntry = roomDeliveryFailState.get(cfg.id) || null;
  const degPeer = (directPeer && peerDegraded(directPeer)) ? directPeer : null;
  const targetPeer = degPeer || directPeer || (failEntry && failEntry.peerId ? peers().find(p => p.id === failEntry.peerId) : null);
  const showDegraded = Boolean(degPeer || failEntry);
  degBanner.hidden = !showDegraded;
  if (showDegraded) {
   const detail = (degPeer && peerBackendError(degPeer)) || (failEntry && failEntry.detail) || '';
   const baseText = t('로컬 봇 API 연결이 끊겨 메시지를 전달할 수 없습니다', 'Local bot API is unreachable; messages cannot be delivered');
   if ($('ktmDegradedText')) $('ktmDegradedText').textContent = detail ? (baseText + ' · ' + detail) : baseText;
   const targetId = targetPeer ? targetPeer.id : (failEntry && failEntry.peerId ? failEntry.peerId : '');
   const canAct = Boolean(targetId && (!targetPeer || peerSupportsReconnect(targetPeer) || degPeer || failEntry));
   const inFlight = Boolean(targetId && peerReconnectInFlight.has(targetId));
   const probeBtn = $('ktmDegradedProbeBtn');
   const restartBtn = $('ktmDegradedRestartBtn');
   if (probeBtn) {
    probeBtn.hidden = !canAct;
    probeBtn.disabled = inFlight;
    probeBtn.setAttribute('aria-busy', String(inFlight));
    probeBtn.dataset.peerId = targetId;
    setKubBtnLabel(probeBtn, t('연결 재점검', 'Probe'));
    probeBtn.setAttribute('aria-label', t('연결 재점검', 'Probe connection'));
   }
   if (restartBtn) {
    restartBtn.hidden = !canAct;
    restartBtn.disabled = inFlight;
    restartBtn.setAttribute('aria-busy', String(inFlight));
    restartBtn.dataset.peerId = targetId;
    setKubBtnLabel(restartBtn, t('브리지 재시작', 'Restart Bridge'));
    restartBtn.setAttribute('aria-label', t('브리지 재시작', 'Restart Bridge'));
   }
  }
 }
 if (!isHistory && !roomUnreadDividerSnapshotted.has(cfg.id)) {
  roomUnreadDividerSnapshotted.add(cfg.id);
  const meNow = mePeer();
  const firstUnreadId = meNow ? computeFirstUnreadMessageId(raw, meNow.id, delivered, linkEndpointId) : null;
  if (firstUnreadId != null) roomUnreadDividerId[cfg.id] = firstUnreadId;
  else delete roomUnreadDividerId[cfg.id];
 }
 if (!isHistory) markIncomingRead(raw);
 renderHubBotNeedsYouBar();
 if (hbRoom) void loadHubBotBriefing();
 const timeline = groupRoomTimeline(raw,cfg,roomIdx.map);
 const threadIndex = buildReplyThreadsIndex(timeline);
 lastRenderedRoomTimeline = timeline;
 lastRenderedRoomThreadIndex = threadIndex;
 lastRenderedRoomCfg = cfg;
 const isAutoReadBaselineInit = ensureAutoReadBaseline(cfg, timeline);
 const typingPeers = isHistory ? [] : roomTypingPeers(cfg, raw);
 const pendingOptimistic = isHistory ? [] : optimisticListForRoom(optimisticMessages, cfg.id);
 renderMessengerTypingBar(cfg, raw);
 renderMessengerQueueBar(cfg, raw);
 renderKtmApprovalBanner();
 const unansweredIds = isHistory ? [] : collectRoomUnansweredMsgIds(timeline);
 renderKtmUnansweredJumpBar(cfg, unansweredIds);
 const msgSig = [
  cfg.id,
  lang,
  typeof chatDensity !== 'undefined' ? chatDensity : '',
  typeof chatFontScale !== 'undefined' ? String(chatFontScale) : '',
  typeof bookmarksStore !== 'undefined' && bookmarksStore && typeof bookmarksStore.sig === 'function' ? bookmarksStore.sig(cfg.id) : '',
  typeof msgReactionsStore !== 'undefined' && msgReactionsStore && typeof msgReactionsStore.sig === 'function' ? msgReactionsStore.sig(timeline.map(it => it.id)) : '',
  typeof ktmReactionFilterOnly !== 'undefined' && ktmReactionFilterOnly ? 'rf1' : 'rf0',
  typeof roomWindowLimits !== 'undefined' && roomWindowLimits ? String(roomWindowLimits.get(cfg.id) || 120) : '120',
  typeof threadIndex !== 'undefined' && threadIndex && threadIndex.sig ? threadIndex.sig : '',
  canUseTts() ? 'tts' : 'notts',
  histTopState,
  !timeline.length && !typingPeers.length && !(typeof optimisticListForRoom === 'function' && typeof optimisticMessages !== 'undefined' && optimisticListForRoom(optimisticMessages, cfg.id).length) ? 'empty' : 'has',
  typeof roomUnreadDividerId !== 'undefined' ? text(roomUnreadDividerId[cfg.id]) : '',
  typeof ktmRoomSearchState !== 'undefined' && ktmRoomSearchState.open ? (text(ktmRoomSearchState.query) + ':' + text(ktmRoomSearchState.index)) : '',
  typeof optimisticSigForRoom === 'function' && typeof optimisticMessages !== 'undefined' ? optimisticSigForRoom(optimisticMessages, cfg.id) : '',
  (displayed?.approvals || []).map(a => a.id + ':' + a.status + ':' + a.relay_message_id + ':' + text(a.decision_note)).join(','),
  typeof peers === 'function' ? peers().map(p => p.id + ':' + text(p.avatar_character) + ':' + text(p.avatar_shape) + ':' + text(p.avatar_color)).join(',') : '',
  ...timeline.map(it => text(it.id) + ':' + (it.ids ? it.ids.join(',') : '') + ':' + it.undelivered + ':' + text(it.unanswered_cleared_at || '') + ':' + (it.recipients || []).map(r => text(r.replied_at || '') + '/' + text(r.unanswered_cleared_at || '')).join(',') + ':' + unansweredMinutesForMsg(it) + ':' + (typeof threadIndex !== 'undefined' && threadIndex ? (threadIndex.getCount(it) + ':' + threadIndex.getLatestReplyId(it)) : '')),
 ].join('|');
 const prevScrollHeight = log.scrollHeight, prevScrollTop = log.scrollTop;
 const wasNearBottom = !preserveScroll && (scrollToBottom || (log.scrollHeight - log.scrollTop - log.clientHeight < 64));
 const needsMessageRebuild = scrollToBottom || log.dataset.renderSig !== msgSig;
 if (!needsMessageRebuild) {
  syncTypingHost(log, typingPeers);
  const didAutoJumpNoRebuild = maybeAutoJumpToUnanswered(cfg, timeline, unansweredIds);
  if (!didAutoJumpNoRebuild && wasNearBottom) log.scrollTop = log.scrollHeight;
  if (typeof renderThreadDrawerIfOpen === 'function') renderThreadDrawerIfOpen();
  if (typeof renderGalleryDrawerIfOpen === 'function') renderGalleryDrawerIfOpen();
  if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
  return;
 }
 if (!scrollToBottom && !preserveScroll && hasSelectionInside(log)) { deferredSelectionRenders.add('messenger'); return; }
 log.dataset.renderSig = msgSig;
 const existingTypingHost = log.querySelector('.kt-typing-host');
 log.replaceChildren();
 if (histTopState !== 'none' && timeline.length) {
  const topRow = el('div','kt-date-row kt-history-top');
  if (histTopState === 'loading') {
   topRow.append(el('span','kt-date',t('이전 대화 불러오는 중…','Loading earlier messages…')));
  } else if (histTopState === 'more') {
   const moreBtn = el('button','kt-history-more',t('↑ 이전 대화 더 보기','↑ Load earlier messages'));
   moreBtn.type = 'button';
   moreBtn.addEventListener('click',() => loadOlderRoomHistory(cfg.id));
   topRow.append(moreBtn);
  } else if (histTopState === 'start') {
   topRow.append(el('span','kt-date',t('대화의 시작입니다','Beginning of conversation')));
  }
  log.append(topRow);
 }
 if (!timeline.length && !typingPeers.length && !pendingOptimistic.length) {
  const emptyText = cfg.type === 'all' ? t('전체 봇 대상 대화가 아직 없습니다. 아래에 전체 지시를 입력해 보세요. (개별 1:1 지시는 전체 대화기록에서 볼 수 있습니다)', 'No broadcast messages yet. Send a command below (1:1 messages appear in All History).')
   : (isHistory ? t('아직 기록된 대화가 없습니다.','No recorded messages yet.')
    : (isPeerPair ? t(cfg.name + ' 봇 간 대화가 아직 없습니다.','No bot-to-bot messages between ' + cfg.name + ' yet.')
     : (cfg.isTaskRoom ? t(cfg.name + ' 업무 전용 주제 대화방입니다. 이 업무에 대한 지시나 질문을 보내보세요.', 'Dedicated topic room for ' + cfg.name + '. Send instructions or follow-ups for this task below.')
      : (isGroup && cfg.bot_relay ? t(cfg.name + ' 봇 단톡방에 아직 메시지가 없습니다. 첫 주제를 던져 봇 간 대화를 시작해 보세요.','No messages in ' + cfg.name + ' yet. Drop a topic below to start bot-to-bot discussion.')
       : t(cfg.name + ' 대화방에 아직 메시지가 없습니다. 첫 지시를 보내보세요.', 'No messages in ' + cfg.name + ' yet. Send the first command below.')))));
  const emptyBox = el('div', 'empty-state');
  emptyBox.append(el('p','empty',emptyText));
  const emptyActs = el('div', 'empty-state-acts');
  if (isHistory) {
   const goAllBtn = el('button', 'empty-state-cta primary', t('📢 전체 대화방 열기', '📢 Open All Room'));
   goAllBtn.type = 'button';
   goAllBtn.addEventListener('click', () => selectMessengerRoom('all'));
   emptyActs.append(goAllBtn);
  } else {
   const starterText = t('현재 진행 상황 요약해줘', 'Give me a quick status update');
   const starterBtn = el('button', 'empty-state-cta primary', t('✨ "' + starterText + '" 입력', '✨ Fill "' + starterText + '"'));
   starterBtn.type = 'button';
   starterBtn.addEventListener('click', () => {
    const inp = $('ktmInput');
    if (inp) {
     inp.value = starterText;
     draftStore.set(cfg.id, starterText);
     updateKtmTargetSummary(cfg);
     if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
     inp.focus();
    }
   });
   const focusBtn = el('button', 'empty-state-cta', t('💬 직접 입력하기', '💬 Start typing'));
   focusBtn.type = 'button';
   focusBtn.addEventListener('click', () => { if ($('ktmInput')) $('ktmInput').focus(); });
   emptyActs.append(starterBtn, focusBtn);
  }
  emptyBox.append(emptyActs);
  log.append(emptyBox);
 } else {
  const peerRightId = isPeerPair ? (cfg.members[1] || '') : '';
  const unreadDividerTargetId = !isHistory ? roomUnreadDividerId[cfg.id] : null;
  let unreadDividerInserted = false;
  let prevDay = '';
  let prevItemMeta = null;
  const roomBookmarkIds = new Set(bookmarksStore.list(cfg.id).map(x => String(x.id)));
  const reactionFiltered = (typeof ktmReactionFilterOnly !== 'undefined' && ktmReactionFilterOnly && typeof msgReactionsStore !== 'undefined' && msgReactionsStore)
   ? timeline.filter(it => it && it.id != null && msgReactionsStore.hasAny(it.id))
   : timeline;
  const winLimit = (typeof roomWindowLimits !== 'undefined' && roomWindowLimits && roomWindowLimits.get(cfg.id)) || 120;
  const winSlice = typeof sliceRoomWindow === 'function' ? sliceRoomWindow(reactionFiltered, winLimit) : { visible: reactionFiltered, hiddenCount: 0, hasOlder: false, total: reactionFiltered.length };
  const visibleTimeline = winSlice.visible;
  if (winSlice.hasOlder) {
   const olderWrap = el('div', 'ktm-load-older-wrap');
   const olderBtn = el('button', 'ktm-load-older-btn', t('↑ 이전 메시지 ' + winSlice.hiddenCount + '건 더 보기', '↑ Load ' + winSlice.hiddenCount + ' older messages'));
   olderBtn.type = 'button';
   olderBtn.id = 'ktmLoadOlderBtn';
   olderBtn.setAttribute('aria-label', t('이전 메시지 더 불러오기', 'Load older messages in this room'));
   olderBtn.addEventListener('click', () => {
    if (typeof roomWindowLimits !== 'undefined' && roomWindowLimits) {
     roomWindowLimits.set(cfg.id, winLimit + 120);
     renderMessengerMain(false, true);
    }
   });
   olderWrap.append(olderBtn);
   log.append(olderWrap);
  }
  for (let index = 0; index < visibleTimeline.length; index++) {
   const item = visibleTimeline[index], next = visibleTimeline[index + 1];
   const dayKey = chatDayKey(item.sent_at), minuteKey = chatMinuteKey(item.sent_at);
   const sentAtMs = Date.parse(item.sent_at);
   if (dayKey && dayKey !== prevDay) {
    const div = el('div','kt-date-row'); div.append(el('span','kt-date',chatDayLabel(item.sent_at))); log.append(div);
    prevDay = dayKey; prevItemMeta = null;
   }
   let brokeByUnread = false;
   if (unreadDividerTargetId != null && !unreadDividerInserted) {
    const matchesUnread = item.id === unreadDividerTargetId || (Array.isArray(item.ids) && item.ids.includes(unreadDividerTargetId));
    if (matchesUnread) {
     unreadDividerInserted = true;
     brokeByUnread = true;
     const uDiv = el('div', 'kt-unread-divider');
     uDiv.setAttribute('role', 'separator');
     uDiv.append(el('span', 'kt-unread-divider-label', t('여기까지 읽었습니다', 'New messages')));
     log.append(uDiv);
     prevItemMeta = null;
    }
   }
   const isPeerRightBot = isPeerPair && !item.fromMe && !!peerRightId && item.fromId === peerRightId;
   const isRight = item.fromMe || isPeerRightBot;
   const routeKey = isHistory ? (item.room + ':' + item.recipients.map(r => r.id).join(',')) : '';
   const itemTargetTag = (!isPeerPair && cfg.type !== 'direct' && item.recipients.length === 1 && !isMeSender(item.toId)) ? item.toId : '';
   const senderKey = (item.fromMe ? '__ME__' : (item.fromId + ':' + itemTargetTag)) + '|' + routeKey;
   const curMeta = { senderKey, dayKey, sentAtMs, breaksGroup: brokeByUnread };
   if (prevItemMeta && shouldShowTimeGapPill(prevItemMeta, curMeta, 1800000)) {
    const gapRow = el('div', 'kt-time-gap-row');
    gapRow.append(el('span', 'kt-time-gap', localHourMinute(item.sent_at) || relative(item.sent_at)));
    log.append(gapRow);
    prevItemMeta = null;
   }
   const isSameGroup = shouldGroupMessages(prevItemMeta, curMeta, 300000);
   const nextRouteKey = next && isHistory ? (next.room + ':' + next.recipients.map(r => r.id).join(',')) : '';
   const nextTargetTag = next && !isPeerPair && cfg.type !== 'direct' && next.recipients.length === 1 && !isMeSender(next.toId) ? next.toId : '';
   const nextKey = next ? ((next.fromMe ? '__ME__' : (next.fromId + ':' + nextTargetTag)) + '|' + nextRouteKey) : '';
   const nextHasUnreadDivider = Boolean(next && unreadDividerTargetId != null && !unreadDividerInserted && (next.id === unreadDividerTargetId || (Array.isArray(next.ids) && next.ids.includes(unreadDividerTargetId))));
   const nextMeta = next ? { senderKey: nextKey, dayKey: chatDayKey(next.sent_at), sentAtMs: Date.parse(next.sent_at), breaksGroup: nextHasUnreadDivider } : null;
   const nextSameMinute = next && shouldGroupMessages(curMeta, nextMeta, 300000) && minuteKey !== '' && chatMinuteKey(next.sent_at) === minuteKey;
   const row = el('div','kt-row ' + (isRight ? 'right' : 'left') + (isPeerRightBot ? ' peer-b' : '') + (isSameGroup ? ' cont' : ' first'));
   const senderName = item.fromMe ? t('나','Me') : displayName(item.fromId,item.fromAlias);
   const senderColor = item.fromMe ? 'var(--amber)' : colorForEndpoint(item.fromId);
   const senderPeer = !item.fromMe ? peers().find(p => p.id === item.fromId) : null;
   if (!isRight) {
    if (!isSameGroup) {
     const botAvEl = senderPeer && !isHuman(senderPeer) ? createBotAvatarEl(senderPeer, 'sm') : null;
     const av = el('div', 'kt-avatar' + (botAvEl ? ' has-bot-av' : ''), botAvEl ? null : peerInitials(senderName));
     if (botAvEl) av.append(botAvEl);
     else { av.style.background = senderColor; av.style.color = contrastTextForHex(senderColor); }
     av.title = senderName;
     row.append(av);
    } else row.append(el('div','kt-avatar-spacer'));
   }
   const col = el('div','kt-col');
   const roomTagLabel = () => {
    if (item.room === 'all') return t('전체 대화방 (' + item.recipients.length + '명)', 'All Room (' + item.recipients.length + ')');
    if (item.room && item.room.startsWith('task:')) return '📋 ' + roomConfig(item.room).name;
    if (item.room && item.room.startsWith('grp:')) return roomConfig(item.room).name;
    if (item.room && item.room.startsWith('peer:')) return roomConfig(item.room).name;
    if (item.room && item.room.startsWith('direct:')) return displayName(item.room.slice(7)) + ' · 1:1';
    return '';
   };
   if (!isSameGroup && !item.fromMe) {
    const senderEl = el('div','kt-sender');
    const suffix = isHistory && item.room
     ? ' · ' + (item.room === 'all' ? t('전체방','All') : (item.room.startsWith('direct:') ? '1:1' : (item.room.startsWith('task:') ? ('📋 ' + roomConfig(item.room).name) : ((item.room.startsWith('grp:') || item.room.startsWith('peer:')) ? roomConfig(item.room).name : '→ ' + displayName(item.toId)))))
     : (itemTargetTag ? ' → ' + displayName(itemTargetTag) : '');
    senderEl.textContent = senderName + suffix;
    col.append(senderEl);
   } else if (!isSameGroup && item.fromMe && isHistory) {
    col.append(el('div','ktm-route-tag','→ ' + (roomTagLabel() || item.recipients.map(r => displayName(r.id)).join(', '))));
   } else if (!isSameGroup && item.fromMe && isPeerPair) {
    col.append(el('div','ktm-route-tag',t('나','Me') + ' → ' + item.recipients.map(r => displayName(r.id)).join(', ')));
   } else if (!isSameGroup && item.fromMe && !isHistory && (cfg.type === 'group' || cfg.type === 'all') && item.recipients.length === 1) {
    col.append(el('div','ktm-route-tag','→ ' + displayName(item.recipients[0].id)));
   }
   const wrap = el('div','kt-bubble-wrap');
   const isBookmarked = item.id != null && roomBookmarkIds.has(String(item.id));
   const hrcSpec = !item.fromMe ? parseHubBotReportCard(item.text) : null;
   const hrcFallback = !item.fromMe && !hrcSpec ? parseHubBotCardFallback(item.text) : null;
   const isDocBot = Boolean(hrcSpec || hrcFallback);
   if (isDocBot) row.classList.add('msg-doc-row');
   const bubble = el('article','kt-bubble' + (isHistory ? '' : ' selectable') + (isBookmarked ? ' is-bookmarked' : '') + (isDocBot ? ' msg-doc-bot' : ''));
   if (item.id != null) bubble.dataset.msgId = String(item.id);
   if (item.ids && item.ids.length) bubble.dataset.msgIds = item.ids.join(',');
   if (isBookmarked) {
    const bmBadge = el('span', 'kt-bookmark-badge', '★ ' + t('북마크됨', 'Saved'));
    bubble.append(bmBadge);
   }
   if (item.replyToId) {
    const quoteBtn = el('button','kt-quote');
    quoteBtn.type = 'button';
    const qWho = item.replyToFromId ? (isMeSender(item.replyToFromId) ? t('나','Me') : displayName(item.replyToFromId, item.replyToAlias)) : (item.replyToAlias || t('메시지','Message'));
    const qPreview = clipText((item.replyToText || t('원본 메시지','Original message')).replace(/\s+/g,' '), 52);
    quoteBtn.append(el('span','kt-quote-who',t(qWho + '에게 답장','Reply to ' + qWho)),el('span','kt-quote-txt',qPreview));
    quoteBtn.title = t('클릭하여 원본 메시지로 이동','Click to jump to original message');
    quoteBtn.addEventListener('click',event => { event.stopPropagation(); jumpToMessageBubble(item.replyToId); });
    bubble.append(quoteBtn);
   }
   if (isHistory && item.room) {
    bubble.title = t('클릭하여 해당 대화방으로 이동','Click to open this room');
    bubble.addEventListener('click',() => selectMessengerRoom(item.room));
   } else if (item.recipients.length > 1) {
    bubble.title = item.recipients.map(r => displayName(r.id) + ': ' + (r.delivered ? t('전달됨','Delivered') : t('대기중','Queued'))).join(' · ');
   }
   const ap = !item.fromMe ? approvalForMessage(item) : null;
   const parsedChoices = (!item.fromMe && (!isHistory || Boolean(ap))) ? extractMessageChoices(item.text) : { bodyText: item.text, choices: [] };
   const displayBody = parsedChoices.choices.length ? parsedChoices.bodyText : item.text;
   const sumSplit = item.fromMe ? /^([\s\S]*?)\n\n(--- (?:모인 의견|Collected opinions) \((\d+)[^)]*\) ---\n[\s\S]*)$/.exec(text(displayBody)) : null;
   if (isDocBot) {
    const docQuote = el('div','msg-doc-quote');
    if (hrcSpec) docQuote.append(renderHubBotReportCard(hrcSpec, { onSend: prompt => sendHubBotCardPrompt(prompt) }));
    else docQuote.append(renderHubBotCardFallbackNote(hrcFallback));
    bubble.append(docQuote);
    if (hrcFallback) {
     const prose = [text(hrcFallback.before), text(hrcFallback.after)].join('\n\n').trim();
     if (prose) bubble.append(renderMentionParagraph(prose, bubble));
    }
   } else if (sumSplit) {
    if (sumSplit[1].trim()) bubble.append(renderMentionParagraph(sumSplit[1].trim(), bubble));
    const det = document.createElement('details'); det.className = 'kt-summary-details';
    const sm = document.createElement('summary');
    sm.textContent = t('📎 첨부된 그룹 의견 ' + sumSplit[3] + '건 보기', '📎 View ' + sumSplit[3] + ' bundled opinions');
    const pre = document.createElement('pre'); pre.textContent = sumSplit[2].trim();
    det.append(sm, pre);
    bubble.append(det);
   } else if (text(displayBody).trim()) {
    const foldMeta = typeof formatMessageFoldMeta === 'function' ? formatMessageFoldMeta(displayBody) : { shouldFold: false, readingLabel: '' };
    const skipFoldForVisuals = typeof messageHasVisualBlocks === 'function' && messageHasVisualBlocks(displayBody);
    const bodyNode = renderMentionParagraph(displayBody, bubble);
    if (foldMeta.shouldFold && !skipFoldForVisuals) {
     const foldWrap = el('div', 'kt-fold-wrap is-folded');
     foldWrap.append(bodyNode);
     const foldBar = el('div', 'kt-fold-bar');
     const foldBtn = el('button', 'kt-fold-toggle', t('더 보기', 'Show more'));
     foldBtn.type = 'button';
     foldBtn.dataset.msgFoldToggle = '1';
     foldBtn.setAttribute('aria-expanded', 'false');
     foldBtn.setAttribute('aria-label', t('긴 메시지 펼치기 또는 접기', 'Toggle long message fold'));
     foldBtn.addEventListener('click', ev => {
      ev.stopPropagation();
      const folded = foldWrap.classList.toggle('is-folded');
      foldBtn.setAttribute('aria-expanded', String(!folded));
      foldBtn.textContent = folded ? t('더 보기', 'Show more') : t('접기', 'Show less');
     });
     const readChip = el('span', 'kt-read-chip', foldMeta.readingLabel);
     foldBar.append(foldBtn, readChip);
     bubble.append(foldWrap, foldBar);
    } else {
     bubble.append(bodyNode);
    }
   }
   const splitNoticeTaskId = typeof extractTopicRoomNoticeTaskId === 'function' ? extractTopicRoomNoticeTaskId(item.text) : null;
   if (splitNoticeTaskId) {
    const jumpWrap = el('div', 'kt-topic-jump-wrap');
    const jumpBtn = el('button', 'kt-topic-jump-btn');
    jumpBtn.type = 'button';
    jumpBtn.dataset.taskRoomId = 'task:' + splitNoticeTaskId;
    const jumpLabel = t('업무 #' + splitNoticeTaskId + ' 주제방 열기', 'Open Task #' + splitNoticeTaskId + ' Topic Room');
    jumpBtn.setAttribute('aria-label', jumpLabel);
    jumpBtn.title = jumpLabel;
    jumpBtn.append(createKubaiIcon('board', { size: 'sm' }), el('span', 'kub-lbl', jumpLabel));
    jumpBtn.addEventListener('click', event => {
     event.stopPropagation();
     openMessengerRoom('task:' + splitNoticeTaskId, { explicitJump: true });
    });
    jumpWrap.append(jumpBtn);
    bubble.append(jumpWrap);
   }
   if (!item.fromMe && !isHistory && !ap && !isDocBot && parsedChoices.choices.length) {
    const choiceBox = el('div','kt-choices');
    choiceBox.setAttribute('role','group');
    choiceBox.setAttribute('aria-label', t('선택지','Choices'));
    for (const choiceLabel of parsedChoices.choices) {
     const cBtn = el('button','kt-choice-btn', choiceLabel);
     cBtn.type = 'button';
     cBtn.title = t('클릭하여 이 선택지로 바로 답장','Click to reply with this choice');
     cBtn.addEventListener('click', event => {
      event.stopPropagation();
      for (const b of choiceBox.querySelectorAll('button')) b.disabled = true;
      if (item.id != null) {
       setKtmReply({id:item.id, fromId:item.fromId, senderName, text:displayBody || item.text});
      }
      const inp = $('ktmInput');
      inp.value = choiceLabel;
      updateKtmTargetSummary();
      $('ktmForm').requestSubmit();
     });
     choiceBox.append(cBtn);
    }
    bubble.append(choiceBox);
   }
   if (ap) bubble.append(renderApprovalCard(ap));
   const files = attachmentList(item,true);
   if (files) bubble.append(files);
   const ytCards = renderYouTubeCards(item.text);
   if (ytCards) bubble.append(ytCards);
   const ogCards = renderOgCards(item.text);
   if (ogCards) bubble.append(ogCards);
   const meta = el('div','kt-meta');
   const hasSpeakableText = Boolean(text(item.text).trim()) && canUseTts();
   const ttsKey = makeTtsMessageKey(item);
   if (!isRight && hasSpeakableText) {
    const quickSpeakBtn = el('button','kt-tts-quick kt-speak-btn','🔊');
    quickSpeakBtn.type = 'button';
    quickSpeakBtn.dataset.ttsKey = ttsKey;
    applyTtsBtnState(quickSpeakBtn, activeTtsKey === ttsKey ? activeTtsState : 'idle');
    quickSpeakBtn.addEventListener('click',event => { event.stopPropagation(); speakMessageText(item.text, quickSpeakBtn, ttsKey, { peerId: item.fromId || '' }); });
    meta.append(quickSpeakBtn);
   }
   if (item.undelivered > 0) {
    const unread = el('span','kt-unread',String(item.undelivered));
    unread.title = t(item.undelivered + '명 미전달 (대기중)', item.undelivered + ' undelivered (queued)');
    meta.append(unread);
   }
   const unanswered = messageUnansweredBadge(item);
   let unansRow = null;
   if (unanswered) {
    const clearIds = !isHistory ? unansweredMsgIdsForItem(item) : [];
    unansRow = el('div', 'kt-unans-row');
    if (clearIds.length) {
     const clearBtn = el('button', 'kt-unans-clear-btn', t('해제', 'Clear'));
     clearBtn.type = 'button';
     clearBtn.setAttribute('aria-label', t('이 메시지의 봇 답장 대기 해제', 'Clear waiting-on-bot notice for this message'));
     clearBtn.title = t('이 메시지의 봇 답장 대기 표시를 영구 해제', 'Permanently clear waiting-on-bot notice for this message');
     clearBtn.addEventListener('click', event => {
      event.stopPropagation();
      void clearUnansweredMessages({ ids: clearIds, scope: 'message', triggerBtn: clearBtn });
     });
     unansRow.append(unanswered, clearBtn);
    } else {
     unansRow.append(unanswered);
    }
   }
   if (!nextSameMinute) {
    const tm = el('time','kt-time',localHourMinute(item.sent_at) || relative(item.sent_at));
    tm.title = text(item.sent_at);
    meta.append(tm);
   }
   const acts = el('div','kt-bubble-acts' + (isDocBot ? ' msg-doc-actions' : ''));
   const threadReplyCount = item.id != null ? threadIndex.getCount(item) : 0;
   if (threadReplyCount >= 1) {
    const threadPill = el('button', 'kt-thread-pill', '💬 ' + t(threadReplyCount + '개 답장', threadReplyCount + (threadReplyCount === 1 ? ' reply' : ' replies')));
    threadPill.type = 'button';
    const threadLbl = t('답장 스레드 열기 (' + threadReplyCount + '개 답장)', 'Open reply thread (' + threadReplyCount + (threadReplyCount === 1 ? ' reply)' : ' replies)'));
    threadPill.title = threadLbl;
    threadPill.setAttribute('aria-label', threadLbl);
    threadPill.dataset.threadRootId = String(item.id);
    threadPill.addEventListener('click', event => {
     event.stopPropagation();
     if (typeof openThreadDrawer === 'function') openThreadDrawer(item.id, threadPill);
    });
    acts.append(threadPill);
   }
   if (!isHistory && item.id != null) {
    const replyBtn = el('button','kt-act-btn',t('↩ 답장','↩ Reply'));
    replyBtn.type = 'button'; replyBtn.title = t('이 메시지에 답장/댓글 달기','Reply to this message');
    replyBtn.addEventListener('click',event => {
     event.stopPropagation();
     setKtmReply({id:item.id,fromId:item.fromId,senderName,text:item.text});
    });
    acts.append(replyBtn);
   }
   const copyBtn = el('button','kt-act-btn',t('복사', 'Copy'));
   copyBtn.type = 'button'; copyBtn.title = t('메시지 내용 복사', 'Copy message text');
   copyBtn.addEventListener('click',event => { event.stopPropagation(); copyPlainText(item.text, copyBtn); });
   acts.append(copyBtn);
   if (item.id != null) {
    const bmBtn = el('button', 'kt-act-btn kt-bookmark-btn', isBookmarked ? '★' : '⭐');
    bmBtn.type = 'button';
    bmBtn.setAttribute('aria-pressed', String(isBookmarked));
    const bmLbl = isBookmarked ? t('북마크 해제', 'Remove bookmark') : t('메시지 북마크', 'Bookmark message');
    bmBtn.title = bmLbl;
    bmBtn.setAttribute('aria-label', bmLbl);
    bmBtn.addEventListener('click', event => {
     event.stopPropagation();
     const savedNow = bookmarksStore.toggle(cfg.id, {
      id: item.id,
      text: clipText(item.text, 160),
      senderName,
      sentAt: item.sent_at || '',
     });
     syncBookmarksHeaderUi(cfg.id);
     if ($('ktmBookmarksPopover') && !$('ktmBookmarksPopover').hidden) renderBookmarksPopover(cfg.id);
     renderMessengerMain(false, true);
     showToast(savedNow ? t('⭐ 메시지를 북마크했습니다', '⭐ Message bookmarked') : t('북마크를 해제했습니다', 'Bookmark removed'), 'success');
    });
    acts.append(bmBtn);
   }
   if (isRight && hasSpeakableText) {
    const speakBtn = el('button','kt-act-btn kt-speak-btn','🔊');
    speakBtn.type = 'button';
    speakBtn.dataset.ttsKey = ttsKey;
    applyTtsBtnState(speakBtn, activeTtsKey === ttsKey ? activeTtsState : 'idle');
    speakBtn.addEventListener('click',event => { event.stopPropagation(); speakMessageText(item.text, speakBtn, ttsKey, { peerId: (!item.fromMe && item.fromId) ? item.fromId : '' }); });
    acts.append(speakBtn);
   }
   if (item.id != null && text(item.text).trim()) {
    const pinBtn = el('button','kt-act-btn','📌');
    pinBtn.type = 'button';
    const pinLabel = t('업무로 등록', 'Create task from message');
    pinBtn.title = pinLabel;
    pinBtn.setAttribute('aria-label', pinLabel);
    pinBtn.addEventListener('click',async event => {
     event.stopPropagation();
     pinBtn.disabled = true;
     try {
      const assignees = item.fromMe
       ? item.recipients.map(r => r.id).filter(Boolean)
       : (item.fromId ? [item.fromId] : []);
      const cleanTitle = extractTaskTitleFromMessage(item.text, 80);
      const created = await api('/api/tasks',{method:'POST',body:JSON.stringify({
       ...(cleanTitle ? { title: cleanTitle } : {}),
       description: item.text,
       assignees,
       room_id: cfg.type === 'history' ? (item.room || null) : cfg.id,
       source_message_id: item.id,
       status: item.fromMe ? 'in_progress' : 'review',
      })});
      const createdId = created && created.task ? created.task.id : null;
      pinBtn.textContent = '✓';
      showToast(
       createdId ? t('📌 업무 #' + createdId + ' 등록됨', '📌 Task #' + createdId + ' created') : t('📌 업무가 등록되었습니다', '📌 Task created'),
       'success',
       {
        label: t('현황판 보기', 'View on Board'),
        onClick: () => {
         closeMessengerIfOpenForNav();
         if (createdId) focusBoardTask(createdId);
         else setBoardMode(true);
        },
       }
      );
      setTimeout(() => { pinBtn.textContent = '📌'; pinBtn.disabled = false; }, 1400);
     } catch (error) {
      status('ktmStatus', error.message);
      pinBtn.disabled = false;
     }
    });
    acts.append(pinBtn);
   }
   if (!cfg.isTaskRoom && cfg.type !== 'history' && item.id != null && text(item.text).trim()) {
    const splitBtn = el('button', 'kt-act-btn kt-split-topic-btn');
    splitBtn.type = 'button';
    const splitBtnLabel = t('이 메시지부터 업무 주제로 분리', 'Split to task topic from here');
    splitBtn.title = splitBtnLabel;
    splitBtn.setAttribute('aria-label', splitBtnLabel);
    splitBtn.append(createKubaiIcon('board', { size: 'sm' }));
    splitBtn.addEventListener('click', event => {
     event.stopPropagation();
     openSplitTopicDialog({
      roomId: cfg.id,
      anchorMessageId: item.id,
      anchorText: item.text,
      triggerEl: splitBtn,
     });
    });
    acts.append(splitBtn);
   }
   wrap.append(bubble,meta,acts);
   col.append(wrap);
   if (unansRow) col.append(unansRow);
   if (item.id != null && typeof QUICK_REACTIONS !== 'undefined' && typeof msgReactionsStore !== 'undefined' && msgReactionsStore) {
    const activeReacts = msgReactionsStore.get(item.id);
    const reactRow = el('div', 'kt-react-row');
    reactRow.setAttribute('role', 'group');
    reactRow.setAttribute('aria-label', t('빠른 반응', 'Quick reactions'));
    for (const emoji of QUICK_REACTIONS) {
     const isOn = activeReacts.includes(emoji);
     const rBtn = el('button', 'kt-react-chip' + (isOn ? ' is-active' : ''));
     rBtn.type = 'button';
     rBtn.dataset.reactEmoji = emoji;
     rBtn.setAttribute('aria-pressed', String(isOn));
     rBtn.setAttribute('aria-label', t('메시지에 ' + emoji + ' 반응 토글', 'Toggle ' + emoji + ' reaction'));
     rBtn.append(document.createTextNode(emoji));
     if (isOn) rBtn.append(el('span', 'kt-react-cnt', '1'));
     rBtn.addEventListener('click', ev => {
      ev.stopPropagation();
      msgReactionsStore.toggle(item.id, emoji);
      renderMessengerMain(false, true);
     });
     reactRow.append(rBtn);
    }
    col.append(reactRow);
   }
   row.append(col);
   if (isPeerRightBot) {
    if (!isSameGroup) {
     const botAvEl = senderPeer && !isHuman(senderPeer) ? createBotAvatarEl(senderPeer, 'sm') : null;
     const av = el('div', 'kt-avatar' + (botAvEl ? ' has-bot-av' : ''), botAvEl ? null : peerInitials(senderName));
     if (botAvEl) av.append(botAvEl);
     else { av.style.background = senderColor; av.style.color = contrastTextForHex(senderColor); }
     av.title = senderName;
     row.append(av);
    } else row.append(el('div','kt-avatar-spacer'));
   }
   log.append(row);
   prevItemMeta = curMeta;
  }
  for (const opt of pendingOptimistic) {
   const isFailed = opt.status === 'failed';
   const optRow = el('div', 'kt-row right first ' + (isFailed ? 'failed' : 'pending'));
   optRow.dataset.clientId = opt.clientId;
   const col = el('div', 'kt-col');
   const wrap = el('div', 'kt-bubble-wrap');
   const bubble = el('article', 'kt-bubble');
   if (text(opt.text).trim()) bubble.append(renderMentionParagraph(opt.text, bubble));
   if (Array.isArray(opt.files) && opt.files.length) {
    bubble.append(el('div', 'kt-meta', '📎 ' + opt.files.map(f => f.name).join(', ')));
   }
   const meta = el('div', 'kt-meta kt-opt-meta');
   if (isFailed) {
    meta.append(el('span', 'kt-opt-err', t('전송 실패: ', 'Failed: ') + clipText(opt.error || t('오류', 'Error'), 64)));
    const retryBtn = el('button', 'kt-opt-btn retry', t('재시도', 'Retry'));
    retryBtn.type = 'button';
    retryBtn.title = t('다시 전송', 'Retry sending');
    retryBtn.setAttribute('aria-label', t('전송 실패 메시지 재시도', 'Retry failed message'));
    retryBtn.addEventListener('click', ev => {
     ev.stopPropagation();
     retryOptimisticMessage(opt.roomId, opt.clientId);
    });
    const discardBtn = el('button', 'kt-opt-btn discard', t('✕ 삭제', '✕ Discard'));
    discardBtn.type = 'button';
    discardBtn.title = t('전송 실패 메시지 삭제', 'Discard failed message');
    discardBtn.setAttribute('aria-label', t('전송 실패 메시지 삭제', 'Discard failed message'));
    discardBtn.addEventListener('click', ev => {
     ev.stopPropagation();
     discardOptimisticMessage(opt.roomId, opt.clientId);
    });
    meta.append(retryBtn, discardBtn);
   } else {
    meta.append(el('span', '', t('전송 중…', 'Sending…')));
   }
   wrap.append(bubble);
   col.append(wrap, meta);
   optRow.append(col);
   log.append(optRow);
  }
 }
 if (existingTypingHost) log.append(existingTypingHost);
 syncTypingHost(log, typingPeers);
 if (typeof syncKtmRoomSearchHighlights === 'function') syncKtmRoomSearchHighlights(false);
 const didAutoJump = maybeAutoJumpToUnanswered(cfg, timeline, unansweredIds);
 if (!didAutoJump) {
  if (preserveScroll) log.scrollTop = Math.max(0, prevScrollTop + (log.scrollHeight - prevScrollHeight));
  else if (wasNearBottom) log.scrollTop = log.scrollHeight;
 }
 const latestItemId = timeline.length ? Number(timeline[timeline.length - 1].id || 0) : 0;
 syncKtmScrollBottomState(cfg.id, latestItemId, !didAutoJump && (scrollToBottom || wasNearBottom));
 handleAutoReadNewMessages(cfg, timeline, log, { skipSpeak: isAutoReadBaselineInit || preserveScroll });
 if (typeof renderThreadDrawerIfOpen === 'function') renderThreadDrawerIfOpen();
 if (typeof renderGalleryDrawerIfOpen === 'function') renderGalleryDrawerIfOpen();
 if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
}
function syncTypingHost(log, typingPeers) {
 let host = log.querySelector('.kt-typing-host');
 if (!typingPeers.length) {
  if (host) host.remove();
  return;
 }
 if (!host) {
  host = el('div', 'kt-typing-host');
  log.append(host);
 } else if (host.parentNode !== log || log.lastElementChild !== host) {
  log.append(host);
 }
 const visible = typingPeers.slice(0, 4);
 const wantedIds = new Set(visible.map(tp => tp.id));
 for (const oldRow of [...host.querySelectorAll('.kt-typing-row')]) {
  if (!wantedIds.has(oldRow.dataset.typingPeerId)) oldRow.remove();
 }
 for (const tp of visible) {
  const elapsed = formatTypingElapsed(tp.since);
  const labelTxt = clipText(tp.label, 42);
  let row = [...host.querySelectorAll('.kt-typing-row')].find(el => el.dataset.typingPeerId === tp.id);
  if (!row) {
   row = el('div','kt-row left first kt-typing-row ' + tp.phase);
   row.setAttribute('role','status');
   row.setAttribute('aria-live','polite');
   row.dataset.typingPeerId = tp.id;
   const tpPeer = peers().find(p => p.id === tp.id) || (typeof peerOrHubBotById === 'function' ? peerOrHubBotById(tp.id) : null);
   const tpBotAv = tpPeer && !isHuman(tpPeer) ? createBotAvatarEl(tpPeer, 'sm', { state: 'busy' }) : null;
   const av = el('div', 'kt-avatar' + (tpBotAv ? ' has-bot-av' : ''), tpBotAv ? null : peerInitials(tp.name));
   if (tpBotAv) av.append(tpBotAv);
   else {
    const color = colorForEndpoint(tp.id);
    av.style.background = color; av.style.color = contrastTextForHex(color);
   }
   av.title = tp.name;
   const col = el('div','kt-col');
   col.append(el('div','kt-sender',tp.name));
   const wrap = el('div','kt-bubble-wrap');
   const bubble = el('div','kt-bubble kt-typing-bubble');
   bubble.append(makeTypingDots(), el('span','kt-typing-label',labelTxt));
   const meta = el('div','kt-meta');
   const elapsedEl = el('span','kt-typing-elapsed',elapsed);
   meta.append(elapsedEl);
   meta.hidden = !elapsed;
   wrap.append(bubble, meta);
   col.append(wrap); row.append(av,col);
   host.append(row);
  } else {
   const wantCls = 'kt-row left first kt-typing-row ' + tp.phase;
   if (row.className !== wantCls) row.className = wantCls;
   setTextIfChanged(row.querySelector('.kt-typing-label'), labelTxt);
   const meta = row.querySelector('.kt-meta');
   const elapsedEl = row.querySelector('.kt-typing-elapsed');
   if (elapsedEl) setTextIfChanged(elapsedEl, elapsed);
   if (meta) meta.hidden = !elapsed;
  }
 }
 let more = host.querySelector('.kt-typing-more');
 if (typingPeers.length > visible.length) {
  const moreTxt = t('외 ' + (typingPeers.length - visible.length) + '명 답변 준비 중…', '+' + (typingPeers.length - visible.length) + ' more preparing reply…');
  if (!more) {
   more = el('div','kt-date-row kt-typing-more');
   more.append(el('span','kt-date',moreTxt));
   host.append(more);
  } else {
   setTextIfChanged(more.querySelector('.kt-date'), moreTxt);
   if (host.lastElementChild !== more) host.append(more);
  }
 } else if (more) {
  more.remove();
 }
}
function renderMessenger(scrollToBottom = false) {
 renderMessengerSidebar();
 renderMessengerMain(scrollToBottom);
}
function renderMessengerIfOpen() {
 const dlg = $('messengerDialog');
 if (dlg && dlg.open) renderMessenger(false);
}
let messengerGeom = null, suppressDialogBackdropUntil = 0;
function loadMessengerGeom() {
 try {
  const parsed = JSON.parse(localStorage.getItem('peers_bridge.messengerGeom') || 'null');
  if (!parsed || typeof parsed !== 'object') return null;
  const {left, top, width, height} = parsed;
  if ([left, top, width, height].every(v => typeof v === 'number' && Number.isFinite(v))) return {left, top, width, height};
 } catch {}
 return null;
}
function saveMessengerGeom(geom) {
 try {
  if (geom) localStorage.setItem('peers_bridge.messengerGeom', JSON.stringify(geom));
  else localStorage.removeItem('peers_bridge.messengerGeom');
 } catch {}
}
function clampMessengerGeom(geom) {
 const vw = Math.max(320, window.innerWidth), vh = Math.max(320, window.innerHeight);
 const minW = Math.min(560, vw - 16), maxW = Math.max(minW, vw - 16);
 const minH = Math.min(380, vh - 16), maxH = Math.max(minH, vh - 16);
 const width = Math.round(clampValue(geom.width, minW, maxW));
 const height = Math.round(clampValue(geom.height, minH, maxH));
 const left = Math.round(clampValue(geom.left, 8, Math.max(8, vw - width - 8)));
 const top = Math.round(clampValue(geom.top, 8, Math.max(8, vh - height - 8)));
 return {left, top, width, height};
}
function isMobileViewport() { return window.innerWidth <= 760; }
function applyMessengerGeom(geom) {
 const dlg = $('messengerDialog'); if (!dlg) return;
 if (!geom || isMobileViewport()) {
  dlg.classList.remove('custom-pos');
  dlg.style.left = ''; dlg.style.top = ''; dlg.style.width = ''; dlg.style.height = '';
  return;
 }
 const c = clampMessengerGeom(geom);
 dlg.classList.add('custom-pos');
 dlg.style.left = c.left + 'px';
 dlg.style.top = c.top + 'px';
 dlg.style.width = c.width + 'px';
 dlg.style.height = c.height + 'px';
}
messengerGeom = loadMessengerGeom();
function initMessengerWindowControls() {
 const dlg = $('messengerDialog'); if (!dlg) return;
 let mode = '', pointerId = null, startX = 0, startY = 0, startRect = null;
 const begin = (nextMode, event) => {
  if (event.button !== 0 || isMobileViewport()) return;
  event.preventDefault();
  const rect = dlg.getBoundingClientRect();
  mode = nextMode; pointerId = event.pointerId; startX = event.clientX; startY = event.clientY;
  startRect = {left:rect.left, top:rect.top, width:rect.width, height:rect.height};
  applyMessengerGeom(startRect);
  dlg.classList.add(mode === 'move' ? 'dragging' : 'resizing');
 };
 for (const head of dlg.querySelectorAll('.ktm-side-head, .ktm-head')) {
  head.addEventListener('pointerdown',event => {
   if (event.target.closest('button, input, textarea, select, a, .ktm-head-title.editable')) return;
   begin('move', event);
  });
  head.addEventListener('dblclick',event => {
   if (event.target.closest('button, input, textarea, select, a, .ktm-head-title.editable')) return;
   messengerGeom = null; saveMessengerGeom(null); applyMessengerGeom(null);
  });
 }
 for (const handle of dlg.querySelectorAll('[data-resize]')) {
  handle.addEventListener('pointerdown',event => begin(handle.dataset.resize, event));
 }
 window.addEventListener('pointermove',event => {
  if (!mode || event.pointerId !== pointerId || !startRect) return;
  const dx = event.clientX - startX, dy = event.clientY - startY;
  const vw = Math.max(320, window.innerWidth), vh = Math.max(320, window.innerHeight);
  if (mode === 'move') {
   const left = Math.round(clampValue(startRect.left + dx, 8 - startRect.width + 120, vw - 120));
   const top = Math.round(clampValue(startRect.top + dy, 8, vh - 56));
   messengerGeom = {left, top, width:Math.round(startRect.width), height:Math.round(startRect.height)};
   dlg.style.left = left + 'px'; dlg.style.top = top + 'px';
  } else {
   const minW = Math.min(560, vw - 16), minH = Math.min(380, vh - 16);
   const maxW = Math.max(minW, vw - startRect.left - 8), maxH = Math.max(minH, vh - startRect.top - 8);
   const width = (mode === 'e' || mode === 'se') ? Math.round(clampValue(startRect.width + dx, minW, maxW)) : Math.round(startRect.width);
   const height = (mode === 's' || mode === 'se') ? Math.round(clampValue(startRect.height + dy, minH, maxH)) : Math.round(startRect.height);
   messengerGeom = {left:Math.round(startRect.left), top:Math.round(startRect.top), width, height};
   dlg.style.width = width + 'px'; dlg.style.height = height + 'px';
  }
 });
 const finish = event => {
  if (!mode || event.pointerId !== pointerId) return;
  mode = ''; pointerId = null; startRect = null;
  dlg.classList.remove('dragging','resizing');
  suppressDialogBackdropUntil = Date.now() + 250;
  if (messengerGeom) { messengerGeom = clampMessengerGeom(messengerGeom); applyMessengerGeom(messengerGeom); saveMessengerGeom(messengerGeom); }
 };
 window.addEventListener('pointerup', finish);
 window.addEventListener('pointercancel', finish);
 window.addEventListener('resize',() => { if (dlg.open && messengerGeom) applyMessengerGeom(messengerGeom); });
}
initMessengerWindowControls();
function openMessengerRoom(roomId, opts = {}) {
 const dlg = $('messengerDialog'); if (!dlg) return;
 closePairPopover(false);
 closeHostPopover(false);
 const nextRoom = roomId || activeRoomId;
 if (activeRoomId && nextRoom && activeRoomId !== nextRoom) {
  clearRoomUnreadDivider(activeRoomId);
 }
 if (nextRoom) activeRoomId = nextRoom;
 ktmRoomOpenNonce += 1;
 ktmUnansweredJumpState = {
  roomId: activeRoomId,
  ids: [],
  index: -1,
  hiddenNonce: -1,
  forceJumpOnHistoryLoad: Boolean(opts && opts.focusUnanswered),
 };
 if (opts && opts.explicitJump) {
  ktmUnansweredAutoJumpedNonce = ktmRoomOpenNonce;
 }
 syncRoomDraftOnSwitch(activeRoomId);
 hideGroupEditor(); closeMentionMenu(); clearKtmReply();
 if (typeof closeThreadDrawer === 'function') closeThreadDrawer(false);
 if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(false);
 if (typeof closeKtmGoalEditor === 'function') closeKtmGoalEditor(false);
 if (!dlg.open) dlg.showModal();
 if (typeof markOnboardingMilestone === 'function') markOnboardingMilestone('room');
 if (typeof renderKtmOutboxBar === 'function') renderKtmOutboxBar();
 if (typeof syncSplitPaneLayout === 'function') syncSplitPaneLayout();
 if (messengerGeom) applyMessengerGeom(messengerGeom);
 else if (isMobileViewport()) applyMessengerGeom(null);
 renderMessenger(true);
 if (typeof ceoInboxState !== 'undefined' && typeof api === 'function' && activeRoomId) {
  const _respondItems = ceoInboxState && ceoInboxState.data && Array.isArray(ceoInboxState.data.respond) ? ceoInboxState.data.respond : [];
  const _targetRoom = String(activeRoomId).trim();
  const _hasRespond = _respondItems.some(item => item && (
   String(item.room_id || '').trim() === _targetRoom
   || (_targetRoom.startsWith('direct:') && !String(item.room_id || '').trim() && String(item.peer_id || '').trim() === _targetRoom.slice(7))
  ));
  if (_hasRespond) {
   if (!(ceoInboxState.clearingRooms instanceof Set)) ceoInboxState.clearingRooms = new Set();
   if (!ceoInboxState.clearingRooms.has(_targetRoom)) {
    ceoInboxState.clearingRooms.add(_targetRoom);
    const _viewerId = typeof ceoInboxViewerId === 'function' ? ceoInboxViewerId() : '';
    void api('/api/messages/clear-unanswered', {
     method: 'POST',
     body: JSON.stringify({ scope: 'respond', room_id: _targetRoom, viewer_id: _viewerId }),
    }).then(() => {
     if (typeof refreshCeoInbox === 'function') return refreshCeoInbox({ silent: true });
    }).catch(() => {}).finally(() => {
     ceoInboxState.clearingRooms.delete(_targetRoom);
    });
   }
  }
 }
 if (activeRoomId === HUBBOT_ROOM_ID) void maybeSeedHubBotWelcome();
 if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
 if (typeof renderKtmGoalBar === 'function') renderKtmGoalBar(activeRoomId);
 if (typeof updateKtmNextUnreadPill === 'function') updateKtmNextUnreadPill();
 const activeItem = $('ktmRoomList') && $('ktmRoomList').querySelector('.ktm-room-item.active');
 if (activeItem && typeof activeItem.scrollIntoView === 'function') activeItem.scrollIntoView({block:'nearest',inline:'nearest'});
 if (roomConfig(activeRoomId).type !== 'history' && !isMobileViewport()) $('ktmInput').focus();
}
function showGroupEditor(roomIdToEdit = null, prechecked = []) {
 editingGroupId = roomIdToEdit;
 const existing = roomIdToEdit ? customRooms.find(r => r.id === roomIdToEdit) : null;
 const isTaskEdit = Boolean(roomIdToEdit && isTaskRoomId(roomIdToEdit));
 $('ktmGroupEditorTitle').textContent = existing ? (isTaskEdit ? t('업무 대화방 멤버 편집','Edit Task Room Members') : t('대화방 멤버 편집','Edit Group Members')) : (isTaskEdit ? t('업무 대화방 멤버 편집','Edit Task Room Members') : t('새 초대 대화방','New Group Room'));
 $('ktmGroupName').value = existing ? existing.name : (isTaskEdit ? (roomConfig(roomIdToEdit).rawName || '') : '');
 const relayCb = $('ktmGroupBotRelay');
 if (relayCb) relayCb.checked = existing ? Boolean(existing.bot_relay) : false;
 $('ktmGroupSave').textContent = (existing || isTaskEdit) ? t('저장','Save') : t('대화방 열기','Open Room');
 const picked = new Set(existing ? existing.members : prechecked);
 const box = $('ktmMemberPicks'); box.replaceChildren();
 for (const bot of botPeers()) {
  const isLive = online(bot);
  const row = el('label','ktm-member-pick' + (isLive ? '' : ' offline')), cb = document.createElement('input');
  cb.type = 'checkbox'; cb.value = bot.id; cb.checked = picked.has(bot.id);
  const dot = el('i','kt-peer-dot'); dot.style.background = isLive ? 'var(--live-dot)' : 'var(--dead-dot)';
  row.append(cb,dot,el('span','ktm-pick-name',peerLabel(bot)),el('span',isLive ? 'badge ok' : 'badge off',isLive ? 'ON' : 'OFF'));
  box.append(row);
 }
 $('ktmGroupEditor').hidden = false;
 $('ktmGroupName').focus();
}
function hideGroupEditor() { $('ktmGroupEditor').hidden = true; editingGroupId = null; }
let renamingGroupId = null;
function cancelInlineRename() {
 renamingGroupId = null;
 const cfg = roomConfig(activeRoomId);
 const form = $('ktmRenameForm'), title = $('ktmRoomTitle'), btn = $('ktmRenameBtn'), badge = $('ktmBotRelayBadge');
 if (form) form.hidden = true;
 if (title) title.hidden = false;
 if (btn) btn.hidden = cfg.type !== 'group';
 if (badge) badge.hidden = !(cfg.type === 'group' && cfg.bot_relay);
}
function openInlineRename() {
 const cfg = roomConfig(activeRoomId);
 if (cfg.type !== 'group') return;
 const grp = customRooms.find(r => r.id === cfg.id);
 if (!grp) return;
 renamingGroupId = cfg.id;
 const input = $('ktmRenameInput');
 input.value = grp.name || '';
 $('ktmRoomTitle').hidden = true;
 $('ktmRenameBtn').hidden = true;
 const badge = $('ktmBotRelayBadge');
 if (badge) badge.hidden = true;
 $('ktmRenameForm').hidden = false;
 input.focus();
 input.select();
}
async function commitInlineRename() {
 if (!renamingGroupId) return;
 const targetId = renamingGroupId;
 const nextName = $('ktmRenameInput').value.trim().slice(0, 48);
 customRooms = customRooms.map(r => r.id === targetId ? {...r, name: nextName} : r);
 saveCustomRooms();
 renamingGroupId = null;
 renderMessenger(false);
 try {
  await api('/api/rooms/' + encodeURIComponent(targetId), {method:'PATCH', body:JSON.stringify({name: nextName})});
 } catch (error) {
  status('ktmStatus', error.message);
 }
}
function renderKtmFiles() {
 const bar = $('ktmFileBar'); bar.replaceChildren(); bar.hidden = !ktmPendingFiles.length;
 ktmPendingFiles.forEach((file,idx) => {
  const chip = el('span','ktm-file-chip',file.name + ' (' + fileSize(file.size) + ') ');
  const rm = el('button','','×'); rm.type = 'button'; rm.style.cssText = 'padding:0 4px;border:0;background:transparent;font-size:12px';
  rm.addEventListener('click',() => { ktmPendingFiles.splice(idx,1); renderKtmFiles(); });
  chip.append(rm); bar.append(chip);
 });
}
$('openMessenger').addEventListener('click',() => openMessengerRoom(firstUnreadRoomId() || activeRoomId));
$('openDirectChat').addEventListener('click',() => {
 const peer = peers().find(p => p.id === selected); if (!peer) return;
 if (isHuman(peer)) openMessengerRoom('all');
 else if (isHost(peer)) { const rep = hostChildren(peer.id)[0]; openMessengerRoom(rep ? 'direct:' + rep.id : 'all'); }
 else openMessengerRoom('direct:' + peer.id);
});
$('ktmClose').addEventListener('click',() => { cancelInlineRename(); $('messengerDialog').close(); });
$('ktmStopBtn').addEventListener('click',() => { void interruptWorkingBotsInActiveRoom(); });
$('ktmWorkToggle').addEventListener('click',() => { ktmWorkExpanded = !ktmWorkExpanded; renderMessengerWorkBar(roomConfig(activeRoomId)); });
$('ktmGoAll').addEventListener('click',() => selectMessengerRoom('all'));
$('ktmRenameBtn').addEventListener('click',openInlineRename);
$('ktmRoomTitle').addEventListener('click',() => { if (roomConfig(activeRoomId).type === 'group') openInlineRename(); });
$('ktmRenameForm').addEventListener('submit',event => { event.preventDefault(); commitInlineRename(); });
$('ktmRenameCancel').addEventListener('click',cancelInlineRename);
$('ktmRenameInput').addEventListener('keydown',event => {
 if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); cancelInlineRename(); }
});
$('messengerDialog').addEventListener('click',event => { if (Date.now() < suppressDialogBackdropUntil) return; if (event.target === $('messengerDialog')) $('messengerDialog').close(); });
$('messengerDialog').addEventListener('cancel', event => {
 if ($('ktmGalleryDrawer') && !$('ktmGalleryDrawer').hidden) {
  event.preventDefault();
  if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(true);
  return;
 }
 if ($('ktmThreadDrawer') && !$('ktmThreadDrawer').hidden) {
  event.preventDefault();
  if (typeof closeThreadDrawer === 'function') closeThreadDrawer(true);
  return;
 }
 if ($('ktmGoalEditForm') && !$('ktmGoalEditForm').hidden) {
  event.preventDefault();
  if (typeof closeKtmGoalEditor === 'function') closeKtmGoalEditor(true);
 }
});
$('messengerDialog').addEventListener('close',() => {
 if (ktmDraftRoomId && ktmDraftRoomId !== 'history' && $('ktmInput')) {
  draftStore.set(ktmDraftRoomId, $('ktmInput').value);
 }
 clearRoomUnreadDivider(activeRoomId);
 ktmDraftRoomId = '';
 if ($('ktmToast')) { $('ktmToast').hidden = true; $('ktmToast').replaceChildren(); }
 if (typeof closeKtmRoomSearch === 'function') closeKtmRoomSearch(false);
 if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(false);
 if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(false);
 if (typeof closeThreadDrawer === 'function') closeThreadDrawer(false);
 if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(false);
 if (typeof closeSlashMenu === 'function') closeSlashMenu();
 resetAutoReadBaseline();
 if (voiceCallState.active) void endVoiceCall({ silent: true });
});
