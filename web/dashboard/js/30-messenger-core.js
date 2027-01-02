// --- Unified KakaoTalk Command Messenger (개별 / 선택 초대 그룹 / 전체 대화방) ---
function loadCustomRooms() {
 try {
  const parsed = JSON.parse(localStorage.getItem('peers_bridge.chatRooms') || '[]');
  if (!Array.isArray(parsed)) return [];
  return parsed.filter(r => r && typeof r.id === 'string' && Array.isArray(r.members)).map(r => ({id:text(r.id),name:text(r.name),members:r.members.map(text).filter(Boolean),bot_relay:Boolean(r.bot_relay),color:normalizeTopicColorId(r.color)}));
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
 customRooms = serverRooms.map(r => ({id:text(r.id),name:text(r.name),members:r.members.map(text).filter(Boolean),bot_relay:Boolean(r.bot_relay),color:normalizeTopicColorId(r.color)}));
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
  const act = peerActivity(peer, cfg.id);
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
  const hostAgents = Array.isArray(host.agents) && !(typeof live !== 'undefined' && !live) ? host.agents : [];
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
  const act = peerActivity(p, cfg.id);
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
 if (typeof jumpToOverviewDecisions === 'function') {
  jumpToOverviewDecisions(document.activeElement);
  return;
 }
 ceoInboxState.lane = 'decide';
 openCeoInboxDrawer();
}
const ktmPinnedMsgTaskMap = new Map();
function ktmPinnedMsgKey(item, roomId) {
 if (!item) return roomId + ':';
 return item.id || (roomId + ':' + item.ts);
}
async function createKtmTaskFromPinnedMessage(item, cfg) {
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
 const task = created && created.task ? created.task : null;
 const linkedRoomId = task && task.room_id ? String(task.room_id).trim() : '';
 if (task && task.id && linkedRoomId) ktmPinnedMsgTaskMap.set('task-room:' + task.id, linkedRoomId);
 return task ? task.id : null;
}
function syncKtmPinnedTaskButton(pinBtn, createdId) {
 pinBtn.textContent = createdId ? '✓ #' + createdId : '✓';
 pinBtn.classList.add('kt-pin-done');
 const openLabel = createdId
  ? t('업무 #' + createdId + ' 열기', 'Open task #' + createdId)
  : t('업무 열기', 'Open task');
 pinBtn.title = openLabel;
 pinBtn.setAttribute('aria-label', openLabel);
 pinBtn.disabled = false;
}
function openKtmPinnedTask(createdId) {
 const tid = Number(createdId);
 if (Number.isInteger(tid) && tid > 0) {
  const boardTask = typeof boardTasks === 'function'
   ? boardTasks().find(tk => tk && Number(tk.id) === tid)
   : null;
  const linkedRoomId = String(
   ktmPinnedMsgTaskMap.get('task-room:' + tid) || (boardTask && boardTask.room_id) || ''
  ).trim();
  if (linkedRoomId.startsWith('grp:') || linkedRoomId.startsWith('task:')) {
   openMessengerRoom(linkedRoomId, { explicitJump: true });
   if (typeof openKtmBotPanel === 'function') openKtmBotPanel(null);
   return;
  }
  openMessengerRoom('task:' + tid, { explicitJump: true });
  return;
 }
 closeMessengerIfOpenForNav();
 setBoardMode(true);
}
function wireKtmPinTaskButton(pinBtn, item, cfg) {
 const pinLabel = t('업무로 등록', 'Create task from message');
 pinBtn.textContent = '📌';
 pinBtn.title = pinLabel;
 pinBtn.setAttribute('aria-label', pinLabel);
 const pinRoomId = cfg.type === 'history' ? (item.room || '') : cfg.id;
 const msgKey = ktmPinnedMsgKey(item, pinRoomId);
 if (ktmPinnedMsgTaskMap.has(msgKey)) syncKtmPinnedTaskButton(pinBtn, ktmPinnedMsgTaskMap.get(msgKey));
 pinBtn.addEventListener('click',async event => {
  event.stopPropagation();
  if (ktmPinnedMsgTaskMap.has(msgKey)) {
   openKtmPinnedTask(ktmPinnedMsgTaskMap.get(msgKey));
   return;
  }
  if (pinBtn.disabled) return;
  pinBtn.disabled = true;
  pinBtn.textContent = '…';
  try {
   const createdId = await createKtmTaskFromPinnedMessage(item, cfg);
   ktmPinnedMsgTaskMap.set(msgKey, createdId);
   syncKtmPinnedTaskButton(pinBtn, createdId);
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
  } catch (error) {
   status('ktmStatus', error.message);
   pinBtn.disabled = false;
   pinBtn.textContent = '📌';
  }
 });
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
 if (status === 'review') return t('확인 필요','Needs review');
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
   label = t('주제방', 'Topic room');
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
 focusApproval: null,
 focusApprovalNeedsScroll: false,
 focusApprovalSettled: false,
};
function clearCeoInboxFocusApproval(id) {
 const current = ceoInboxState.focusApproval;
 if (!current || current.id == null) return false;
 if (id != null && Number(current.id) !== Number(id)) return false;
 ceoInboxState.focusApproval = null;
 ceoInboxState.focusApprovalNeedsScroll = false;
 ceoInboxState.focusApprovalSettled = false;
 return true;
}
function ceoInboxReconcileFocusRefresh(data, sentFocusId, hasFocusApproval) {
 if (sentFocusId == null || !hasFocusApproval) return { clearFocus: false, settled: false };
 const decideRows = data && Array.isArray(data.decide) ? data.decide : [];
 const present = decideRows.some(row => row && Number(row.id) === Number(sentFocusId));
 return present ? { clearFocus: false, settled: true } : { clearFocus: true, settled: false };
}
function ceoInboxFocusSelection(items, focusApproval, settled = false) {
 const list = Array.isArray(items) ? items.slice() : [];
 if (!focusApproval || focusApproval.id == null) return { items: list, focus: null };
 const focusId = Number(focusApproval.id);
 const matching = list.findIndex(row => Number(row && row.id) === focusId);
 if (matching >= 0 && text(list[matching].status || 'pending') !== 'pending') return { items: list, focus: null };
 if (matching < 0) {
  if (settled) return { items: list, focus: null };
  return { items: [focusApproval, ...list], focus: focusApproval };
 }
 if (matching > 0) return { items: [list[matching], ...list.slice(0, matching), ...list.slice(matching + 1)], focus: focusApproval };
 return { items: list, focus: focusApproval };
}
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
 const hasCanon = counts && typeof counts.canonical_ceo_total === 'number' && Number.isFinite(counts.canonical_ceo_total);
 const canonFromState = typeof simplePendingCanonicalState !== 'undefined' && simplePendingCanonicalState && typeof simplePendingCanonicalState.count === 'number' && Number.isFinite(simplePendingCanonicalState.count)
  ? simplePendingCanonicalState.count
  : null;
 const total = hasCanon
  ? Math.max(0, Math.floor(counts.canonical_ceo_total))
  : (canonFromState !== null ? Math.max(0, Math.floor(canonFromState)) : num(counts && counts.total_action));
 if (badge) {
  badge.hidden = total === 0;
  badge.textContent = total > 99 ? '99+' : String(total);
  badge.title = total > 0 ? t('지금 결정 필요 ' + total + '건', total + ' CEO decisions need attention') : '';
 }
 const btn = $('openCeoInboxBtn');
 if (btn) btn.setAttribute('aria-label', total > 0 ? t('인박스 열기 (결정 필요 ' + total + '건)', 'Open Inbox (' + total + ' decisions needed)') : t('인박스 열기', 'Open Inbox'));
 if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
 if (hasCanon) {
  if (typeof setSimplePendingCanonicalCount === 'function') setSimplePendingCanonicalCount(counts.canonical_ceo_total);
  else if (typeof syncSimplePendingPill === 'function') syncSimplePendingPill(counts.canonical_ceo_total);
 } else if (typeof syncSimplePendingPill === 'function') {
  syncSimplePendingPill();
 }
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
  decide: t('승인', 'Approve'),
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
 const rawCanon = ceoInboxState.data && typeof ceoInboxState.data.canonical_ceo_total === 'number' && Number.isFinite(ceoInboxState.data.canonical_ceo_total)
  ? Math.max(0, Math.floor(ceoInboxState.data.canonical_ceo_total))
  : (typeof counts.canonical_ceo_total === 'number' && Number.isFinite(counts.canonical_ceo_total)
   ? Math.max(0, Math.floor(counts.canonical_ceo_total))
   : undefined);
 return {
  decide: num(counts.decide),
  unblock: num(counts.unblock),
  respond: num(counts.respond),
  activity: num(counts.activity),
  total_action: num(counts.total_action),
  ...(rawCanon !== undefined ? { canonical_ceo_total: rawCanon } : {}),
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
 ceoInboxState.focusApproval = null;
 ceoInboxState.focusApprovalNeedsScroll = false;
 ceoInboxState.focusApprovalSettled = false;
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
async function openTaskOnBoard(taskId) {
 const tid = Number(taskId);
 if (!Number.isInteger(tid) || tid <= 0) return;
 const itemId = String(tid);
 let task = (typeof boardTasks === 'function' ? boardTasks() : []).find(row => Number(row && row.id) === tid) || null;
 if (!task) {
  let resp = null;
  try {
   resp = await api('/api/tasks/' + encodeURIComponent(itemId));
  } catch {
   resp = null;
  }
  if (resp && resp.task && Number(resp.task.id) === tid) {
   task = resp.task;
   if (typeof upsertDisplayedTaskForRoute === 'function') upsertDisplayedTaskForRoute(task);
   else if (typeof displayed !== 'undefined' && displayed && typeof displayed === 'object') {
    const rows = Array.isArray(displayed.tasks) ? displayed.tasks : [];
    if (!rows.some(row => Number(row && row.id) === tid)) displayed = {...displayed, tasks: [...rows, task]};
   }
  }
 }
 if (!task) {
  if (typeof showToast === 'function') showToast(t('업무를 불러올 수 없습니다.', 'Task is unavailable.'), 'warn');
  return;
 }
 if (typeof ceoInboxPinnedTask !== 'undefined') ceoInboxPinnedTask = task;
 if (typeof resetBoardFiltersForRoute === 'function') resetBoardFiltersForRoute();
 if (typeof focusBoardTask === 'function') focusBoardTask(tid);
 requestAnimationFrame(() => { if (typeof openTaskInspector === 'function') openTaskInspector(tid, null); });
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
 if (typeof captureApprovalFormDrafts === 'function') captureApprovalFormDrafts(list);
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
 if (typeof restoreApprovalFormDrafts === 'function') restoreApprovalFormDrafts(list);
}
function flushCeoInboxDeferredRender() {
 if (!ceoInboxState.renderDeferred) return false;
 ceoInboxState.renderDeferred = false;
 renderCeoInboxItems();
 return true;
}
function renderCeoInboxItems() {
 const list = $('ceoInboxList');
 const empty = $('ceoInboxEmpty');
 if (!list) return;
 captureCeoInboxApprovalDrafts();
 if (typeof isApprovalFormFocused === 'function' && isApprovalFormFocused(list)) {
  ceoInboxState.renderDeferred = true;
  if (typeof bindApprovalFormDeferredFlush === 'function') bindApprovalFormDeferredFlush(list);
  return;
 }
 ceoInboxState.renderDeferred = false;
 list.replaceChildren();
 const data = ceoInboxState.data || {};
 const lane = ceoInboxState.lane;
 let items = Array.isArray(data[lane]) ? data[lane] : [];
 if (lane === 'decide' && ceoInboxState.focusApproval && text(ceoInboxState.focusApproval.status || 'pending') !== 'pending') {
  ceoInboxState.focusApproval = null;
  ceoInboxState.focusApprovalNeedsScroll = false;
 }
 if (lane === 'decide' && ceoInboxState.focusApproval) {
  const selection = ceoInboxFocusSelection(items, ceoInboxState.focusApproval, ceoInboxState.focusApprovalSettled);
  items = selection.items;
  if (!selection.focus) clearCeoInboxFocusApproval();
 }
 const focusCardId = lane === 'decide' && ceoInboxState.focusApproval ? Number(ceoInboxState.focusApproval.id) : null;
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
   if (typeof setApprovalRenderSurface === 'function') setApprovalRenderSurface('inbox');
   const card = renderApprovalCard({...item, status: item.status || 'pending'});
   if (typeof setApprovalRenderSurface === 'function') setApprovalRenderSurface('chat');
   if (card && focusCardId !== null && Number(item.id) === focusCardId) {
    if (card.classList && typeof card.classList.add === 'function') card.classList.add('is-focus-target');
    card.tabIndex = -1;
   }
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
 if (focusCardId !== null && ceoInboxState.focusApprovalNeedsScroll && !ceoInboxState.loading) {
  const focusId = focusCardId;
  ceoInboxState.focusApprovalNeedsScroll = false;
  requestAnimationFrame(() => {
   const currentFocus = ceoInboxState.focusApproval;
   if (!currentFocus || Number(currentFocus.id) !== focusId) return;
   const card = list.querySelector('[data-approval-id="' + focusId + '"]');
   if (!card) return;
   card.tabIndex = -1;
   if (card.classList && typeof card.classList.add === 'function') card.classList.add('is-focus-target');
   if (typeof card.scrollIntoView === 'function') card.scrollIntoView({ behavior: 'smooth', block: 'center' });
   const field = typeof card.querySelector === 'function' ? card.querySelector('input:not([type="hidden"]), textarea') : null;
   const target = field || card;
   if (target && typeof target.focus === 'function') {
    try { target.focus({ preventScroll: true }); } catch { try { target.focus(); } catch {} }
   }
  });
 }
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
 const focusApproval = ceoInboxState.focusApproval;
 let sentFocusId = null;
 if (focusApproval && focusApproval.id != null && text(focusApproval.status || 'pending') === 'pending') {
  sentFocusId = Number(focusApproval.id);
  params.set('focus_approval_id', String(focusApproval.id));
 }
 const promise = api('/api/inbox?' + params.toString()).then(data => {
  ceoInboxState.data = data && typeof data === 'object' ? data : null;
  if (sentFocusId != null) {
   const current = ceoInboxState.focusApproval;
   const reconciliation = ceoInboxReconcileFocusRefresh(ceoInboxState.data, sentFocusId, Boolean(current && current.id != null && Number(current.id) === sentFocusId));
   if (reconciliation.clearFocus) clearCeoInboxFocusApproval(sentFocusId);
   else if (reconciliation.settled) ceoInboxState.focusApprovalSettled = true;
  }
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
 if (typeof openReviewDecisionModal === 'function' && ceoInboxState.focusApproval) {
  const focused = ceoInboxState.focusApproval;
  clearCeoInboxFocusApproval();
  openReviewDecisionModal({ kind: 'approval', approval: focused }, document.activeElement);
  return;
 }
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
  if (typeof jumpToOverviewDecisions === 'function') {
   jumpToOverviewDecisions(btn);
   return;
  }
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
 // The first load runs from bootstrap(), after the session probe, so a signed-out page logs no 401.
}
initCeoInbox();
function computeVisibleSidebarUnreadCount(details = null) {
 const roomIdx = buildRoomIndex(messengerMessagePool());
 const visibleRoomIds = new Set(['all']);
 if (typeof hubBotSnapshot === 'function' && hubBotSnapshot()) visibleRoomIds.add('direct:hubbot');
 for (const room of customRooms) {
  const rid = text(room && room.id).trim();
  if (!rid) continue;
  if (isTaskRoomId(rid) || !isGroupRoomArchived(rid)) visibleRoomIds.add(rid);
 }
 for (const bot of botPeers()) {
  const botId = text(bot && bot.id).trim();
  if (botId) visibleRoomIds.add('direct:' + botId);
 }
 for (const rid of roomIdx.map.values()) {
  if (text(rid).startsWith('peer:')) visibleRoomIds.add(rid);
 }
 const unreadCount = unreadForMe(roomIdx.sorted, m => visibleRoomIds.has(roomIdx.map.get(m))).length;
 const pendingApprovals = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 const pendingApprovalsByRoom = new Map();
 for (const ap of pendingApprovals) {
  const roomId = resolveCanonicalApprovalRoomId(ap);
  if (roomId) pendingApprovalsByRoom.set(roomId, (pendingApprovalsByRoom.get(roomId) || 0) + 1);
 }
 const visibleApprovalRoomIds = new Set(visibleRoomIds);
 if (visibleRoomIds.has('direct:hubbot')) visibleApprovalRoomIds.add('hubbot');
 let pendingApprovalCount = 0;
 for (const [rid, cnt] of pendingApprovalsByRoom) {
  if (visibleApprovalRoomIds.has(rid)) pendingApprovalCount += cnt;
 }
 if (details && typeof details === 'object') {
  details.unreadCount = unreadCount;
  details.pendingApprovals = pendingApprovalCount;
 }
 return unreadCount + pendingApprovalCount;
}
function updateUnreadBadge() {
 const badge = $('messengerUnread');
 const visibleBadgeDetails = {};
 const count = computeVisibleSidebarUnreadCount(visibleBadgeDetails);
 const unreadCount = visibleBadgeDetails.unreadCount || 0;
 const pendingApprovals = visibleBadgeDetails.pendingApprovals || 0;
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
async function markIncomingRead(messages, opts = {}) {
 const me = mePeer(); if (!me) return;
 const ids = messages.filter(m => m && !delivered(m) && linkEndpointId(m.to_id) === me.id && Number.isInteger(m.id) && !readAckInFlight.has(m.id)).map(m => m.id);
 if (!ids.length) return;
 for (const id of ids) readAckInFlight.add(id);
 const req = {method:'POST',body:JSON.stringify({ids})};
 if (opts && opts.keepalive === true) req.keepalive = true;
 try { await api('/api/messages/read',req); } catch {}
 finally { for (const id of ids) readAckInFlight.delete(id); }
}
function markActiveRoomReadOnLeave(roomId, opts = {}) {
 if (!roomId) return;
 const cfg = roomConfig(roomId);
 if (!cfg || cfg.id !== roomId || cfg.type === 'history') return;
 const raw = roomRawMessages(cfg, buildRoomIndex(messengerMessagePool()));
 void markIncomingRead(raw, opts);
 if (typeof ktmRoomSettleBegin === 'function') ktmRoomSettleBegin(roomId);
 clearRoomUnreadDivider(roomId);
 updateUnreadBadge();
 const unloading = Boolean(opts && (opts.unloading || opts.keepalive));
 if (!unloading) {
  if (typeof renderMessengerRooms === 'function') renderMessengerRooms({ force: true });
  else if (typeof renderMessengerSidebar === 'function') renderMessengerSidebar({ force: true });
 }
}
/** A bot's own answer ends its work a moment later; do not flash the sign in between. */
const AFTER_ANSWER_QUIET_MS = 3000;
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
 return { activity: 'working', activity_detail: t('작업 중…', 'Working…'), activity_updated_at: Date.now() };
}
function roomTypingPeers(cfg, raw) {
 if (!cfg || cfg.type === 'history') return [];
 // Without the live stream nobody knows whether a bot still works.
 if (typeof live !== 'undefined' && !live) return [];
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
  // HubBot always says itself whether it works; there is nothing to guess.
  const awaitingRecent = text(memberId) !== 'hubbot' && awaitingReply && ageSinceMe >= -5000 && ageSinceMe < INFERRED_ROOM_TYPING_WINDOW_MS;
  const act = peerActivity(bot);
  // The hub itself ends activity that went silent, so its word needs no age limit here.
  const actAfterBotReply = lastBotMs === 0 || (act.since && act.since > lastBotMs + 2000) || now - lastBotMs > AFTER_ANSWER_QUIET_MS;
  const isQueueOnly = text(act.detail).trim() === '대기열 처리중';
  const showExplicit = act.explicit && (awaitingReply || (cfg.type === 'direct' && actAfterBotReply && !isQueueOnly));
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
 const hubRoomOwn = text(cfg.id) === 'direct:hubbot';
 const hubRoom = hubRoomOwn || (Array.isArray(cfg.members) && cfg.members.some(id => text(id) === 'hubbot'));
 let hbTyping = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 const hbOptimistic = hubRoom && (!hbTyping || hbTyping.activity !== 'working') && typeof hubBotOptimisticWorking === 'function' ? hubBotOptimisticWorking() : null;
 if (hbOptimistic && !(hbTyping && hbTyping.activity === 'working')) hbTyping = Object.assign({}, hbTyping || {}, hbOptimistic);
 if (hbTyping && !(hbTyping.activity === 'working')) hbTyping = null;
 // Newer hubs name the rooms HubBot works for.
 const hbRooms = hbTyping && !hbOptimistic && Array.isArray(hbTyping.working_rooms) ? hbTyping.working_rooms : null;
 if (hbRooms && !hbRooms.includes(cfg.id)) hbTyping = null;
 // Same guard as !out.some((x) => x.id === 'hubbot'): never emit HubBot twice.
 if (hubRoom && hbTyping && !out.some(x => x.id === 'hubbot')) {
  const hbPeer = hubBotPeer(hbTyping);
  const hbStamp = hbTyping.activity_updated_at;
  const since = (typeof hbStamp === 'number' && hbStamp > 0) ? hbStamp : Date.now();
  out.push({ bot: hbPeer, id: 'hubbot', name: hbPeer.display_name || '허브봇', phase: 'working', label: (!(hbRooms && hbRooms.length > 1 && !hubRoomOwn) && hbTyping.activity_detail) || t('작업 중…', 'Working…'), since });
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
 const doing = first.phase === 'waiting' ? t('승인 대기 중…','Awaiting approval…')
  : first.phase === 'queued' ? t('전달 중…','Delivering…')
  : first.phase === 'thinking' ? t('답변 준비 중…','Preparing reply…') : t('작업 중…','Working…');
 const others = typingList.length - 1;
 const txt = isDirect ? doing : first.name + (others ? t(' 외 ' + others + '명', ' +' + others) : '') + ' · ' + doing;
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
const draftStore = createDraftStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.drafts', { debounceMs: 250 });
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
 window.addEventListener('pagehide', () => draftStore.flush());
 window.addEventListener('beforeunload', () => draftStore.flush());
}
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
 if (typeof resetKtmUnreadScrollLanded === 'function') resetKtmUnreadScrollLanded();
}
function syncRoomDraftOnSwitch(nextRoomId) {
 const input = $('ktmInput');
 if (!input) { ktmDraftRoomId = nextRoomId || ''; return; }
 if (ktmDraftRoomId === nextRoomId) return;
 if (ktmDraftRoomId && ktmDraftRoomId !== 'history') {
  draftStore.set(ktmDraftRoomId, input.value);
 }
 draftStore.flush();
 ktmDraftRoomId = nextRoomId || '';
 input.value = (ktmDraftRoomId && ktmDraftRoomId !== 'history') ? draftStore.get(ktmDraftRoomId) : '';
 updateKtmTargetSummary();
 if (typeof syncKtmInputHeight === 'function') syncKtmInputHeight();
}
function selectMessengerRoom(nextRoomId, opts = {}) {
 if (!nextRoomId) return;
 const dlg = $('messengerDialog');
 if (dlg && dlg.open && activeRoomId && activeRoomId !== nextRoomId && activeRoomId !== 'all') {
  markActiveRoomReadOnLeave(activeRoomId);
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
 renderMessengerRooms({ force: true });
 renderMessengerMain(true);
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
 renderMessengerRooms({ force: true });
}
if ($('ktmSidebarSearch')) {
 $('ktmSidebarSearch').addEventListener('input', () => {
  ktmSidebarQuery = $('ktmSidebarSearch').value;
  if ($('ktmSidebarSearchClear')) $('ktmSidebarSearchClear').hidden = !ktmSidebarQuery;
  renderMessengerRooms({ force: true });
 });
 $('ktmSidebarSearch').addEventListener('keydown', event => {
  if (event.key === 'Escape' && $('ktmSidebarSearch').value) {
   event.preventDefault();
   event.stopPropagation();
   ktmSidebarQuery = '';
   $('ktmSidebarSearch').value = '';
   if ($('ktmSidebarSearchClear')) $('ktmSidebarSearchClear').hidden = true;
   renderMessengerRooms({ force: true });
  }
 });
}
if ($('ktmSidebarSearchClear')) {
 $('ktmSidebarSearchClear').addEventListener('click', () => {
  ktmSidebarQuery = '';
  if ($('ktmSidebarSearch')) { $('ktmSidebarSearch').value = ''; $('ktmSidebarSearch').focus(); }
  $('ktmSidebarSearchClear').hidden = true;
  renderMessengerRooms({ force: true });
 });
}
if ($('ktmSidebarFilters')) {
 for (const btn of $('ktmSidebarFilters').querySelectorAll('button[data-filter]')) {
  btn.addEventListener('click', () => {
   ktmSidebarFilter = btn.dataset.filter || 'all';
   for (const b of $('ktmSidebarFilters').querySelectorAll('button[data-filter]')) {
    b.setAttribute('aria-pressed', String(b === btn));
   }
   renderMessengerRooms({ force: true });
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
 const authKey = token || (typeof hubSessionAuthenticated !== 'undefined' && hubSessionAuthenticated && hubAuthRequired ? 'cookie-session' : '');
 if (!authKey || hiddenTaskRoomPrefsLoadedFor === authKey) return;
 hiddenTaskRoomPrefsLoadedFor = authKey;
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
 renderMessengerRooms({ force: true });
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
 showToast(t('완료 주제방을 목록에서 숨겼습니다.', 'Hid the completed topic room from the list.'), 'success');
}
function restoreCompletedTaskRoom(roomId) {
 if (!isCompletedTaskRoom(roomId)) return;
 const ids = new Set(hiddenTaskRoomPrefs.hidden_room_ids);
 for (const id of customRooms.map(r => r.id)) {
  if (id !== roomId && isCompletedTaskRoom(id)) ids.add(id);
 }
 ids.delete(roomId);
 saveHiddenTaskRoomPrefs({ auto_hide_completed: false, hidden_room_ids: [...ids] });
 showToast(t('완료 주제방을 목록에 다시 보이게 했습니다.', 'Restored the completed topic room to the list.'), 'success');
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
  ? t('완료 주제방 목록에 다시 보이기', 'Restore the completed topic room to the list')
  : t('완료 주제방 목록에서 숨기기', 'Hide the completed topic room from the list');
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
