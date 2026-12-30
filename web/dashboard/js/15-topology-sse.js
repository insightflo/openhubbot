function syncSelectionControls() {
 const select = $('flowPeer');
 if (select) select.value = [...select.options].some(option => option.value === selected) ? selected : '';
}
let pairPopoverState = {from_id:'',to_id:'',left_id:'',right_id:'',returnFocus:null};
function closePairPopover(restoreFocus = true) {
 const popover = $('pairPopover');
 if (!popover || popover.hidden) return;
 const hadFocusInside = popover.contains(document.activeElement), target = pairPopoverState.returnFocus;
 popover.hidden = true;
 pairPopoverState = {from_id:'',to_id:'',left_id:'',right_id:'',returnFocus:null};
 if (restoreFocus && hadFocusInside && target && document.contains(target) && typeof target.focus === 'function') target.focus();
}
function chatDayKey(value) {
 const stamp = Date.parse(value);
 if (!Number.isFinite(stamp)) return '';
 const date = new Date(stamp);
 return date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2,'0') + '-' + String(date.getDate()).padStart(2,'0');
}
function chatDayLabel(value) {
 const stamp = Date.parse(value);
 if (!Number.isFinite(stamp)) return '';
 const date = new Date(stamp), now = new Date();
 const sameDay = (a,b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
 const yesterday = new Date(now.getFullYear(),now.getMonth(),now.getDate() - 1);
 const formatted = date.toLocaleDateString(lang === 'en' ? 'en-US' : 'ko-KR',{month:'short',day:'numeric',weekday:'short'});
 if (sameDay(date,now)) return t('오늘 · ', 'Today · ') + formatted;
 if (sameDay(date,yesterday)) return t('어제 · ', 'Yesterday · ') + formatted;
 return date.getFullYear() + '. ' + (date.getMonth() + 1) + '. ' + date.getDate() + '. (' + date.toLocaleDateString(lang === 'en' ? 'en-US' : 'ko-KR',{weekday:'short'}) + ')';
}
function chatMinuteKey(value) {
 const stamp = Date.parse(value);
 if (!Number.isFinite(stamp)) return '';
 const date = new Date(stamp);
 return chatDayKey(value) + ' ' + String(date.getHours()).padStart(2,'0') + ':' + String(date.getMinutes()).padStart(2,'0');
}
function peerInitials(name) {
 const clean = text(name).trim();
 if (!clean) return '?';
 const first = [...clean][0];
 if (/[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/u.test(first)) return first;
 const parts = clean.split(/[\s._-]+/).filter(Boolean);
 if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
 return [...clean].slice(0,2).join('').toUpperCase();
}
function contrastTextForHex(hex) {
 const match = /^#([0-9a-f]{6})$/i.exec(text(hex));
 if (!match) return '#ffffff';
 const n = parseInt(match[1],16), r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
 return (0.299 * r + 0.587 * g + 0.114 * b) > 165 ? '#111827' : '#ffffff';
}
function replayPopoverMessage(message) {
 recordBubble({...message,id:text(message.id || 'message') + ':again'});
 drawBubbles();
 closePairPopover(false);
}
function endpointGroupIds(endpointId) {
 const canonical = linkEndpointId(endpointId), ids = new Set([canonical]);
 for (const peer of peers()) {
  if (linkEndpointId(peer.id) === canonical) ids.add(peer.id);
 }
 return [...ids];
}
function mergeMessagesById(primary, ...others) {
 const byId = new Map();
 for (const list of [...others, primary]) {
  if (!Array.isArray(list)) continue;
  for (const m of list) {
   if (!m || typeof m !== 'object') continue;
   const key = m.id != null ? 'id:' + m.id : (text(m.from_id) + '|' + text(m.to_id) + '|' + text(m.sent_at) + '|' + text(m.text));
   byId.set(key, m);
  }
 }
 return [...byId.values()];
}
function renderPairPopoverContent(scrollToBottom = false) {
 const popover = $('pairPopover'), list = $('pairPopoverList');
 if (!popover || !list || !pairPopoverState.left_id || !pairPopoverState.right_id) return;
 const leftId = pairPopoverState.left_id, rightId = pairPopoverState.right_id;
 const pool = mergeMessagesById(displayed ? displayed.recent_messages : [], pairPopoverState.fetchedMessages || []);
 const matches = pairMessagesFor(pool,leftId,rightId);
 const leftCount = matches.filter(message => linkEndpointId(message.from_id) === leftId).length;
 const title = $('pairPopoverTitle');
 title.replaceChildren();
 const makePill = (peerId, extraClass) => {
  const pill = el('span','kt-peer-pill' + (extraClass ? ' ' + extraClass : ''));
  const dot = el('i','kt-peer-dot'); dot.style.background = colorForEndpoint(peerId);
  const name = el('span','',displayName(peerId));
  pill.title = displayName(peerId);
  pill.append(dot,name);
  return pill;
 };
 title.append(makePill(leftId,'left-side'),el('span','kt-head-arrow','↔'),makePill(rightId,'right-side'));
 $('pairPopoverMeta').textContent = pairPopoverState.loading && !matches.length
  ? t('대화 내역 불러오는 중…','Loading messages…')
  : (matches.length + ' messages (' + leftCount + ' / ' + (matches.length - leftCount) + ') · last ' + (matches.length ? relative(matches[0].sent_at) : 'never'));
 const pairSig = [leftId, rightId, pairPopoverState.loading ? '1' : '0', ...matches.slice(0,40).map(m => text(m.id) + ':' + (delivered(m) ? '1' : '0'))].join('|');
 if (!scrollToBottom && list.dataset.renderSig === pairSig) return;
 if (!scrollToBottom && hasSelectionInside(list)) { deferredSelectionRenders.add('pair'); return; }
 list.dataset.renderSig = pairSig;
 const wasNearBottom = scrollToBottom || (list.scrollHeight - list.scrollTop - list.clientHeight < 48);
 list.replaceChildren();
 if (!matches.length) {
  list.append(el('p','empty', pairPopoverState.loading ? t('대화 내역을 불러오는 중입니다…','Loading conversation history…') : t('이 두 봇 간 메시지가 아직 없습니다.','No messages between these bots yet.')));
  return;
 }
 const chronological = matches.slice(0,40).reverse();
 let prevDay = '', prevSender = '', prevMinute = '';
 for (let index = 0; index < chronological.length; index++) {
  const message = chronological[index], next = chronological[index + 1];
  const senderId = linkEndpointId(message.from_id);
  const senderName = displayName(message.from_id,message.from_alias);
  const senderColor = colorForEndpoint(senderId);
  const dayKey = chatDayKey(message.sent_at), minuteKey = chatMinuteKey(message.sent_at);
  if (dayKey && dayKey !== prevDay) {
   const divider = el('div','kt-date-row');
   divider.append(el('span','kt-date',chatDayLabel(message.sent_at)));
   list.append(divider);
   prevDay = dayKey; prevSender = ''; prevMinute = '';
  }
  const isRight = senderId === rightId;
  const isSameGroup = senderId === prevSender && minuteKey !== '' && minuteKey === prevMinute;
  const nextSameMinute = next && linkEndpointId(next.from_id) === senderId && chatDayKey(next.sent_at) === dayKey && minuteKey !== '' && chatMinuteKey(next.sent_at) === minuteKey;
  const showTime = !nextSameMinute;
  const row = el('div','kt-row ' + (isRight ? 'right' : 'left') + (isSameGroup ? ' cont' : ' first'));
  if (!isRight) {
   if (!isSameGroup) {
    const avatar = el('div','kt-avatar',peerInitials(senderName));
    avatar.style.background = senderColor;
    avatar.style.color = contrastTextForHex(senderColor);
    avatar.title = senderName;
    row.append(avatar);
   } else {
    row.append(el('div','kt-avatar-spacer'));
   }
  }
  const col = el('div','kt-col');
  if (!isSameGroup) {
   const senderEl = el('div','kt-sender');
   if (isRight) {
    const dot = el('i','kt-sender-dot'); dot.style.background = senderColor;
    senderEl.append(dot,document.createTextNode(senderName));
   } else {
    senderEl.textContent = senderName;
   }
   col.append(senderEl);
  }
  const wrap = el('div','kt-bubble-wrap');
  const bubble = el('article','kt-bubble');
  bubble.tabIndex = 0; bubble.setAttribute('role','button');
  bubble.title = 'Click to replay bubble on topology';
  bubble.append(renderMentionParagraph(message.text, bubble));
  const files = attachmentList(message,true);
  if (files) bubble.append(files);
  const ytCards = renderYouTubeCards(message.text);
  if (ytCards) bubble.append(ytCards);
  const ogCards = renderOgCards(message.text);
  if (ogCards) bubble.append(ogCards);
  bubble.addEventListener('click',() => replayPopoverMessage(message));
  bubble.addEventListener('keydown',event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); replayPopoverMessage(message); } });
  const meta = el('div','kt-meta');
  if (!delivered(message)) {
   const unread = el('span','kt-unread','1');
   unread.title = 'Queued (undelivered)';
   meta.append(unread);
  }
  if (showTime) {
   const timeEl = el('time','kt-time',localHourMinute(message.sent_at) || relative(message.sent_at));
   timeEl.title = text(message.sent_at);
   meta.append(timeEl);
  }
  const acts = el('div','kt-bubble-acts');
  const copyBtn = el('button','kt-act-btn','복사');
  copyBtn.type = 'button'; copyBtn.title = '메시지 내용 복사';
  copyBtn.addEventListener('click',event => { event.stopPropagation(); copyPlainText(message.text, copyBtn); });
  acts.append(copyBtn);
  wrap.append(bubble,meta,acts);
  col.append(wrap);
  row.append(col);
  list.append(row);
  prevSender = senderId; prevMinute = minuteKey;
 }
 if (wasNearBottom) list.scrollTop = list.scrollHeight;
}
function refreshOpenPairPopover() {
 const popover = $('pairPopover');
 if (popover && !popover.hidden && pairPopoverState.left_id && pairPopoverState.right_id) renderPairPopoverContent(false);
}
let pairPopoverFetchSeq = 0;
function openPairPopover(fromId,toId,clientX,clientY) {
 const popover = $('pairPopover'), canvas = document.querySelector('.canvas'), list = $('pairPopoverList');
 if (!popover || !canvas || !list) return;
 closePairPopover(false);
 const a = linkEndpointId(fromId), b = linkEndpointId(toId);
 const leftId = selected && selected === a ? b : a;
 const rightId = leftId === a ? b : a;
 const fetchSeq = ++pairPopoverFetchSeq;
 pairPopoverState = {from_id:a,to_id:b,left_id:leftId,right_id:rightId,returnFocus:document.activeElement,loading:true,fetchedMessages:[]};
 popover.hidden = false;
 renderPairPopoverContent(true);
 const rect = canvas.getBoundingClientRect(), x = clientX - rect.left, y = clientY - rect.top;
 const position = clampPopoverPosition(x,y,popover.offsetWidth || 390,popover.offsetHeight || 280,canvas.clientWidth,canvas.clientHeight,16);
 popover.style.left = (position.x + canvas.scrollLeft) + 'px'; popover.style.top = (position.y + canvas.scrollTop) + 'px';
 list.scrollTop = list.scrollHeight;
 $('pairPopoverClose').focus();
 const qA = encodeURIComponent(endpointGroupIds(leftId).join(','));
 const qB = encodeURIComponent(endpointGroupIds(rightId).join(','));
 api('/api/messages?pair_a=' + qA + '&pair_b=' + qB + '&limit=100').then(res => {
  if (fetchSeq !== pairPopoverFetchSeq || popover.hidden) return;
  pairPopoverState.loading = false;
  pairPopoverState.fetchedMessages = Array.isArray(res && res.messages) ? res.messages : [];
  renderPairPopoverContent(true);
 }).catch(() => {
  if (fetchSeq !== pairPopoverFetchSeq || popover.hidden) return;
  pairPopoverState.loading = false;
  renderPairPopoverContent(false);
 });
}
function showPairInFlow() {
 const from = pairPopoverState.from_id;
 if (!from) return;
 setInspectorCollapsed(false);
 selectPeer(from);
 $('flowPeer').value = from;
 setTab('flow');
 closePairPopover(false);
}
function setTab(name) { tab = name; closePairPopover(false); for (const button of document.querySelectorAll('[data-tab]')) { const active = button.dataset.tab === name; button.setAttribute('aria-selected', String(active)); button.tabIndex = active ? 0 : -1; $('panel-' + button.dataset.tab).hidden = !active; } }
function selectPeer(id, options = {}) {
 selected = text(id);
 closePairPopover(false);
 $('forceConfirm').hidden = true; status('editStatus', ''); status('serviceTestStatus', '');
 fillEditor(); syncSelectionControls();
 renderPeers(); renderTopology(); renderFlow(); renderSelectedMessages();
 if (options.switchTab !== false && selected) { setTab('peers'); $('panel-peers').scrollTop = 0; }
}
function isMuted(peer) { return !!(peer && peer.muted); }
const NOTIFY_MODE_VALUES = ['all', 'focus', 'decisions', 'off'];
function normalizeNotifyModeValue(raw, fallback = 'all') {
 const v = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
 return NOTIFY_MODE_VALUES.includes(v) ? v : fallback;
}
function peerNotifyMode(peer) {
 if (!peer) return 'all';
 const explicit = typeof peer.notify_mode === 'string' ? peer.notify_mode.trim().toLowerCase() : '';
 if (NOTIFY_MODE_VALUES.includes(explicit)) return explicit;
 return peer.notify_muted ? 'off' : 'all';
}
function notifyModeLabel(mode) {
 const m = normalizeNotifyModeValue(mode);
 if (m === 'focus') return t('집중', 'Focus');
 if (m === 'decisions') return t('결정만', 'Decisions');
 if (m === 'off') return t('끔', 'Off');
 return t('전체', 'All');
}
function isNotifyMuted(peer) { return peerNotifyMode(peer) === 'off'; }
async function setPeerNotifyMode(peer, nextMode, buttonEl = null, statusId = '') {
 const mode = normalizeNotifyModeValue(nextMode);
 const isHubBotTarget = (typeof peer === 'string' && peer === 'hubbot') || (peer && typeof isHubBot === 'function' && isHubBot(peer));
 const targetId = typeof peer === 'string' ? peer : (peer && peer.id ? peer.id : '');
 if (!targetId) return;
 const realTarget = peers().find(p => p && p.id === targetId) || (typeof peer === 'object' ? peer : null);
 if (!isHubBotTarget && (!realTarget || isHuman(realTarget))) return;
 const name = isHubBotTarget ? t('허브봇', 'HubBot') : (peerLabel(realTarget) || realTarget.alias || targetId);
 const nextMuted = mode === 'off';
 const disableEls = Array.isArray(buttonEl) ? buttonEl : (buttonEl ? [buttonEl] : []);
 for (const el of disableEls) el.disabled = true;
 try {
  await api('/api/peers/' + encodeURIComponent(targetId), {method:'PATCH', body:JSON.stringify({notify_mode: mode})});
  if (isHubBotTarget) {
   try {
    localStorage.setItem('peers_bridge.ktmHubBotNotifyMode', mode);
    localStorage.setItem('peers_bridge.ktmHubBotNotifyMuted', nextMuted ? '1' : '0');
   } catch (e) {}
  }
  for (const snap of [displayed, latest]) {
   if (snap && Array.isArray(snap.peers)) {
    const match = snap.peers.find(p => p && p.id === targetId);
    if (match) { match.notify_mode = mode; match.notify_muted = nextMuted; }
   }
  }
  if (realTarget) { realTarget.notify_mode = mode; realTarget.notify_muted = nextMuted; }
  fillEditor();
  renderPeers();
  if (typeof renderMessengerRooms === 'function') renderMessengerRooms({ force: true });
  renderMessengerIfOpen();
  showToast(
   t('"' + name + '" 알림 모드: ' + notifyModeLabel(mode), '"' + name + '" alert mode: ' + notifyModeLabel(mode)),
   'success'
  );
  if (statusId) status(statusId, '');
  await refresh();
  fillEditor();
  renderPeers();
  renderMessengerIfOpen();
 } catch (error) {
  const errMsg = error && error.message ? error.message : String(error);
  showToast(errMsg, 'warn');
  if (statusId) status(statusId, errMsg);
 } finally {
  for (const el of disableEls) el.disabled = false;
 }
}
async function togglePeerNotifyMute(peer, buttonEl = null, statusId = '') {
 const target = typeof peer === 'string' ? peers().find(p => p.id === peer) : peer;
 if (!target || !target.id || isHuman(target)) return;
 await setPeerNotifyMode(target, isNotifyMuted(target) ? 'all' : 'off', buttonEl, statusId);
}
async function togglePeerMuted(peerId, nextMuted, statusId, buttonEl) {
 if (!peerId) return;
 if (buttonEl) buttonEl.disabled = true;
 try {
  await api('/api/peers/' + encodeURIComponent(peerId), {method:'PATCH', body:JSON.stringify({muted: !!nextMuted})});
  await refresh();
  fillEditor();
  renderMessengerIfOpen();
  if (statusId) status(statusId, '');
 } catch (error) {
  if (statusId) status(statusId, error.message);
 } finally {
  if (buttonEl) buttonEl.disabled = false;
 }
}
function shouldShowMcpActionBtn(peer) {
 if (!peer || isHuman(peer)) return false;
 if (peer.service_config) return false;
 if (isHost(peer) || isAgent(peer)) return false;
 return true;
}
function refreshEditorLiveStatus() {
 const peer = peers().find(p => p.id === selected);
 if (!peer) return;
 const editorLiveState = isMuted(peer) ? t('일시정지됨','paused') : (peerDegraded(peer) ? t('API 끊김','API Degraded') : (online(peer) ? 'online' : 'offline'));
 $('editTitle').textContent = peerLabel(peer) + ' · ' + editorLiveState;
 const edAvBtn = $('editorAvatarBtn');
 const inspAvBtn = $('inspectorAvatarBtn');
 const showBotAvatar = !isHuman(peer);
 if (edAvBtn) {
  edAvBtn.hidden = !showBotAvatar;
  if (showBotAvatar) {
   const edResolved = resolveBotAvatar(peer);
   const edState = resolveLivePeerSlimeState(peer);
   const edSig = edResolved ? (peer.id + ':' + edResolved.character + ':' + edResolved.shape + ':' + edResolved.color + ':' + edState) : '';
   if (edAvBtn.dataset.avatarSig !== edSig) {
    edAvBtn.dataset.avatarSig = edSig;
    edAvBtn.replaceChildren();
    const avEl = createBotAvatarEl(peer, 'lg', { resolved: edResolved, state: edState });
    if (avEl) edAvBtn.append(avEl);
   }
   const edAvLbl = t(peerLabel(peer) + ' 아바타 변경', 'Customize ' + peerLabel(peer) + ' avatar');
   edAvBtn.setAttribute('aria-label', edAvLbl);
   edAvBtn.title = edAvLbl;
  } else {
   edAvBtn.dataset.avatarSig = '';
  }
 }
 if (inspAvBtn) {
  inspAvBtn.hidden = !showBotAvatar;
  if (showBotAvatar) {
   inspAvBtn.textContent = t('🎨 아바타', '🎨 Avatar');
   const btnLbl = t(peerLabel(peer) + ' 아바타 설정 열기', 'Open avatar picker for ' + peerLabel(peer));
   inspAvBtn.setAttribute('aria-label', btnLbl);
   inspAvBtn.title = t('봇 캐릭터 아바타·모양·색상 변경', 'Customize bot character, shape & color');
  }
 }
 const svc = peer.service_config || null;
 let kindLine = '', hostNote = '';
 if (isAgent(peer)) {
  const host = peers().find(p => p.id === peer.host_id);
  const agent = host && Array.isArray(host.agents) ? host.agents.find(a => a && a.id === peer.agent_id) : null;
  kindLine = 'Agent: ' + text(agent ? agent.name || agent.id : peer.agent_id) + ' (' + text(peer.agent_id) + ') · Host: ' + text(host ? host.alias || host.id : peer.host_id || 'unknown');
 } else if (isHost(peer)) {
  kindLine = (svc ? t('멀티 에이전트 호스트 · ','Multi-agent Host · ') + text(svc.provider || 'grokbot') + ' · ' : 'Host · ') + agentCount(peer) + t('개 하위 에이전트',' agents reported');
  const count = peers().filter(p => isAgent(p) && p.host_id === peer.id).length;
  if (count) hostNote = 'Deleting this host also deletes its ' + count + ' agent peer' + (count === 1 ? '' : 's') + ' registered from it.';
 } else if (svc) {
  if (svc.adapter === 'web') {
   kindLine = t('서비스 봇 · ','Service Bot · ') + text(svc.provider || 'web') + ' (' + (svc.cloud_connected ? t('봇 자체 연결됨','Direct bot client') : t('봇 자체 연결','Direct bot setup')) + ')';
  } else if (svc.adapter === 'mcp') {
   kindLine = t('원격 연결 봇 · ','Remote Bot · ') + text(svc.provider || 'mcp') + (svc.provider === 'pickle' ? ' (HTTP API)' : ' (MCP)');
  } else if (svc.adapter === 'api' || svc.adapter === 'webhook') {
   kindLine = t('서비스 봇 · ','Service Bot · ') + text(svc.provider || svc.adapter) + ' (' + t('허브 내장','hub-hosted') + ')';
  } else {
   kindLine = t('서비스 봇 · ','Service Bot · ') + text(svc.provider || svc.adapter);
  }
 }
 $('editKind').textContent = kindLine;
 $('editKind').hidden = !kindLine;
 $('hostDeleteNote').textContent = hostNote;
 $('hostDeleteNote').hidden = !hostNote;

 const muteBtn = $('toggleMutePeer');
 if (muteBtn) {
  const showMute = !isHuman(peer);
  muteBtn.hidden = !showMute;
  if (showMute) {
   const muted = isMuted(peer);
   setKubSlotIcon(muteBtn, muted ? 'play' : 'pause', 'sm');
   setKubBtnLabel(muteBtn, muted ? t('재개','Resume') : t('일시정지','Pause'));
   muteBtn.classList.toggle('mute-active', muted);
  }
 }
 const notifyBtn = $('toggleNotifyMutePeer');
 if (notifyBtn) {
  const showNotify = !isHuman(peer);
  notifyBtn.hidden = !showNotify;
  if (showNotify) {
   const notifyMuted = isNotifyMuted(peer);
   setKubSlotIcon(notifyBtn, notifyMuted ? 'bell-off' : 'bell', 'sm');
   setKubBtnLabel(notifyBtn, notifyMuted ? t('알림 꺼짐','Alerts Off') : t('알림 켜짐','Alerts On'));
   notifyBtn.setAttribute('aria-pressed', String(notifyMuted));
   notifyBtn.classList.toggle('notify-muted', notifyMuted);
   notifyBtn.title = notifyMuted
    ? t('이 봇의 알림이 꺼져 있습니다 · 클릭해 다시 켜기 (대화·작업은 계속 유지)','Alerts from this bot are muted · click to re-enable (chat & work continue)')
    : t('이 봇의 알림만 끄거나 켭니다 (대화·작업은 계속 유지)','Mute or unmute alerts from this bot only (chat & work continue)');
  }
 }
 const wakeBtn = $('wakePeerBtn'), wakeBox = $('wakeStatusBanner');
 const wh = peer.wake_hook && peer.wake_hook.configured ? peer.wake_hook : null;
 const showWake = !!wh && !online(peer);
 if (wakeBtn) {
  wakeBtn.hidden = !showWake;
  wakeBtn.disabled = false;
  setKubSlotIcon(wakeBtn, 'bolt', 'sm');
  setKubBtnLabel(wakeBtn, t('깨우기','Wake'));
 }
 if (wakeBox) {
  wakeBox.hidden = !showWake;
  if (showWake) {
   const cdMs = wh.cooldown_until ? Date.parse(wh.cooldown_until) : 0;
   const inCd = Number.isFinite(cdMs) && cdMs > Date.now();
   setKubBtnLabel('wakeStatusTitle', wh.inherited_from
    ? t('호스트 자동 깨우기 연동됨','Host Auto-Wake Linked')
    : t('자동 깨우기 설정됨','Auto-Wake Configured'));
   const wb = $('wakeStatusBadge');
   wb.className = inCd ? 'badge warn' : (wh.last_status === 'ok' ? 'badge ok' : 'badge');
   wb.replaceChildren();
   if (inCd) {
    wb.append(createKubaiIcon('clock', { size: 'sm' }), el('span', 'kub-lbl', t('쿨다운 중','Cooldown')));
   } else {
    wb.textContent = wh.last_status || wh.kind || 'ready';
   }
   $('wakeStatusDetail').textContent = wh.last_detail
    || (inCd ? t('쿨다운 해제 후 자동으로 깨웁니다.','Will auto-wake after cooldown.') : t('메시지를 보내거나 깨우기 버튼을 누르면 자동으로 깨웁니다.','Wakes automatically on message or button press.'));
  }
 }
 const showReconnect = peerSupportsReconnect(peer) && (online(peer) || peerDegraded(peer));
 const reconnectBusy = peerReconnectInFlight.has(peer.id);
 const inspProbeBtn = $('inspectorReconnectProbeBtn');
 const inspRestartBtn = $('inspectorReconnectRestartBtn');
 if (inspProbeBtn) {
  inspProbeBtn.hidden = !showReconnect;
  inspProbeBtn.disabled = reconnectBusy;
  inspProbeBtn.setAttribute('aria-busy', String(reconnectBusy));
  setKubBtnLabel(inspProbeBtn, t('연결 재점검','Probe Connection'));
  inspProbeBtn.setAttribute('aria-label', t('연결 재점검','Probe Connection'));
  inspProbeBtn.title = t('로컬 봇 API 연결 상태를 다시 점검합니다','Probe local bot API connection');
 }
 if (inspRestartBtn) {
  inspRestartBtn.hidden = !showReconnect;
  inspRestartBtn.disabled = reconnectBusy;
  inspRestartBtn.setAttribute('aria-busy', String(reconnectBusy));
  setKubBtnLabel(inspRestartBtn, t('브리지 재시작','Restart Bridge'));
  inspRestartBtn.setAttribute('aria-label', t('브리지 재시작','Restart Bridge'));
  inspRestartBtn.title = t('브리지 프로세스를 재시작해 연결을 복구합니다','Restart bridge process to recover connection');
 }
 const inspDegBox = $('inspectorDegradedBanner');
 if (inspDegBox) {
  const isDeg = peerDegraded(peer);
  inspDegBox.hidden = !isDeg;
  if (isDeg) {
   setKubBtnLabel('inspectorDegradedTitle', t('로컬 봇 API 연결 끊김','Local Bot API Degraded'));
   if ($('inspectorDegradedBadge')) $('inspectorDegradedBadge').textContent = t('API 끊김','API Degraded');
   if ($('inspectorDegradedDetail')) $('inspectorDegradedDetail').textContent = peerBackendError(peer) || t('로컬 봇 API 응답이 없습니다. 연결 재점검 또는 브리지 재시작을 시도하세요.','Local bot API is unreachable. Try probing or restarting the bridge.');
  }
 }

 const mcpBtn = $('openMcpDialogBtn');
 if (mcpBtn) {
  mcpBtn.hidden = !shouldShowMcpActionBtn(peer);
  mcpBtn.textContent = t('🔌 앱 연결 방법','🔌 Connect App');
  mcpBtn.title = t('사용 중인 AI 앱에 이 봇을 연결하는 방법을 봅니다','Connect this bot to your AI app');
 }

 const banner = $('editServiceBanner');
 if (banner) banner.hidden = !svc;
 if (!svc) return;
 const isApi = svc.adapter === 'api', isWeb = svc.adapter === 'web', isMcp = svc.adapter === 'mcp';
 if ($('editSvcBadge')) {
  $('editSvcBadge').textContent = isMcp
   ? t('🔌 원격 앱 연결 · ','🔌 Remote App · ') + text(svc.provider || 'mcp')
   : (isWeb ? t('🤖 봇 자체 연결 · ','🤖 Direct Bot Setup · ') + text(svc.provider || 'web') : (isApi ? t('⚡ 허브 내장 API 봇 · ','⚡ Hub-hosted API Bot · ') + text(svc.provider || 'api') : t('🔗 허브 내장 Webhook 봇','🔗 Hub-hosted Webhook Bot')));
 }
 if ($('editSvcSummary')) {
  if (isMcp) {
   $('editSvcSummary').textContent = (online(peer) || svc.cloud_connected) ? t('앱 연결됨','App connected') : t('앱에 연결 주소 붙여넣기 필요','Paste connection setup in your app');
  } else if (isWeb) {
   $('editSvcSummary').textContent = [text(svc.endpoint), (online(peer) || svc.cloud_connected) ? t('봇 자체 연결됨','Bot connected directly') : t('봇 대화창 프롬프트로 연결','Connect via bot setup prompt')].filter(Boolean).join(' · ');
  } else {
   $('editSvcSummary').textContent = [text(svc.endpoint), isApi && svc.model ? svc.model : '', svc.has_api_key ? t('API 키 저장됨','API key saved') : t('API 키 없음','No API key')].filter(Boolean).join(' · ');
  }
 }
 const openLink = $('editSvcOpenLink'), guideBtn = $('openSvcGuideBtn');
 if (guideBtn) {
  guideBtn.hidden = !(isWeb || isMcp);
  guideBtn.textContent = isMcp ? t('🔌 연결 방법 보기','🔌 Connection Guide') : t('📋 연결 프롬프트','📋 Setup Prompt');
 }
 if (openLink) {
  const safeUrl = /^https?:\/\//i.test(text(svc.endpoint)) ? text(svc.endpoint) : '';
  openLink.hidden = !isWeb || !safeUrl;
  if (safeUrl) openLink.href = safeUrl;
 }
 const testBtn = $('testServicePeer');
 if (testBtn) testBtn.hidden = isMcp;
}
function fillEditor() {
 const peer = peers().find(p => p.id === selected);
 $('editor').hidden = !peer;
 if ($('peerListView')) $('peerListView').hidden = !!peer;
 if (!peer) return;
 $('editId').textContent = peer.id;
 for (const name of ['alias','role','summary','cwd']) {
  const val = name === 'alias' ? (isHuman(peer) ? text(peer.alias) : (peer.alias_custom ? text(peer.alias) : text(peerLabel(peer) || peer.alias))) : text(peer[name] || (name === 'role' ? 'peer' : ''));
  $('editForm').elements.namedItem(name).value = val;
 }
 const editVoiceField = $('editVoiceField');
 if (editVoiceField) {
  const showVoice = !isHuman(peer);
  editVoiceField.hidden = !showVoice;
  if (showVoice) populatePeerVoiceSelect(peer);
 }
 const svc = peer.service_config || null;
 const isMcp = !!(svc && svc.adapter === 'mcp');
 $('editServiceFields').hidden = !svc || isMcp;
 $('editCwdField').hidden = !!svc;
 if (svc && !isMcp) {
  const isApi = svc.adapter === 'api', isWeb = svc.adapter === 'web';
  $('editSvcEndpoint').value = text(svc.endpoint);
  $('editSvcModel').value = text(svc.model);
  $('editSvcApiKey').value = '';
  $('editSvcApiKey').placeholder = svc.has_api_key ? t('저장됨 · 바꿀 때만 입력','Saved · leave blank to keep') : t('API 키 또는 토큰 입력','Enter API key or token');
  $('editSvcSystemPrompt').value = text(svc.system_prompt);
  const showSubs = isWeb && (svc.provider === 'grokbot' || isHost(peer));
  $('editSvcSubAgentsField').hidden = !showSubs;
  $('editSvcSubAgents').value = Array.isArray(svc.sub_agents) ? svc.sub_agents.join(', ') : '';
  $('editSvcModelField').hidden = !isApi;
  $('editSvcSystemField').hidden = !isApi;
  $('editSvcApiKeyField').hidden = isWeb;
 }
 $('forceNote').textContent = 'This peer is online. Force deletion disconnects it and discards its queued messages.' + (isHost(peer) ? ' Its agent peers are deleted with it.' : '');
 refreshEditorLiveStatus();
}
function renderSelectedMessages() {
 const list = $('peerMsgList'); if (!list) return;
 if (hasSelectionInside(list)) { deferredSelectionRenders.add('history'); return; }
 list.replaceChildren();
 const cntEl = $('peerMsgCount');
 if (!selected) { if (cntEl) cntEl.textContent = '0'; return; }
 const peer = peers().find(p => p.id === selected);
 const messages = (displayed ? displayed.recent_messages : []).filter(m => m.from_id === selected || m.to_id === selected).slice().sort((a,b) => (Date.parse(b.sent_at)||0) - (Date.parse(a.sent_at)||0));
 if (cntEl) cntEl.textContent = String(messages.length);
 if ($('peerHistoryTitle')) $('peerHistoryTitle').textContent = (peer ? peerLabel(peer) + ' · ' : '') + t('송수신 기록 (' + messages.length + '건)', 'Send / Receive (' + messages.length + ')');
 if (!messages.length) { list.append(el('p','empty',t('아직 이 봇과 주고받은 메시지가 없습니다.','No messages sent or received for this peer yet.'))); return; }
 for (const message of messages.slice(0, 20)) {
  const isOut = message.from_id === selected;
  const item = el('article','flow-item' + (delivered(message) ? '' : ' queued'));
  const header = el('header');
  header.append(document.createTextNode(isOut ? 'OUT · ' : 'IN · '));
  appendRouteNames(header,message.from_id,message.from_alias || 'System',message.to_id,message.to_alias || 'Unknown');
  item.append(header,el('p','',message.text));
  const files = attachmentList(message); if (files) item.append(files);
  const footer = el('footer'), time = el('time','',relative(message.sent_at)); time.title = text(message.sent_at);
  footer.append(el('span',isOut ? 'badge' : 'badge ok',isOut ? 'sent' : 'received'),el('span',delivered(message) ? 'badge ok' : 'badge warn',delivered(message) ? 'delivered' : 'queued'),time);
  item.append(footer); list.append(item);
 }
}
function normalizePresenceReason(raw) {
 const src = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : null;
 if (!src) return null;
 const kind = text(src.kind).trim();
 if (kind !== 'approval' && kind !== 'task' && kind !== 'review') return null;
 const labelKo = text(src.label_ko).trim();
 const labelEn = text(src.label_en).trim();
 if (!labelKo || !labelEn) return null;
 const rawId = src.id;
 const id = typeof rawId === 'number' && Number.isInteger(rawId) && rawId > 0
  ? rawId
  : (typeof rawId === 'string' && /^[1-9]\d*$/.test(rawId) ? Number(rawId) : null);
 return { kind, id, label_ko: labelKo, label_en: labelEn };
}
function presenceReasonLabel(reason) {
 const normalized = normalizePresenceReason(reason);
 if (!normalized) return '';
 const ko = typeof lang === 'string' ? lang !== 'en' : true;
 return ko ? normalized.label_ko : normalized.label_en;
}
function deriveHubBotPresenceReason(hubbotSnapshot) {
 const hb = hubbotSnapshot && typeof hubbotSnapshot === 'object' && !Array.isArray(hubbotSnapshot) ? hubbotSnapshot : null;
 if (!hb || hb.online === false || hb.activity === 'working') return null;
 const pending = hb.pending_action && typeof hb.pending_action === 'object' && !Array.isArray(hb.pending_action) ? hb.pending_action : null;
 if (!pending) return null;
 const rawId = pending.id;
 let id = null;
 if (typeof rawId === 'number' && Number.isInteger(rawId) && rawId > 0) id = rawId;
 else if (typeof rawId === 'string' && /^[1-9]\d*$/.test(rawId)) id = Number(rawId);
 if (id !== null) {
  return {
   kind: 'approval',
   id,
   label_ko: '연결됨 · 결정 #' + id + ' 대기',
   label_en: 'Connected · Decision #' + id + ' pending',
  };
 }
 return {
  kind: 'approval',
  id: null,
  label_ko: '연결됨 · 확인 대기',
  label_en: 'Connected · Confirmation pending',
 };
}
const INFERRED_WORK_WINDOW_MS = 180000;
function formatElapsed(sinceMs) {
 if (!Number.isFinite(sinceMs) || sinceMs <= 0) return '';
 const sec = Math.max(0, Math.floor((Date.now() - sinceMs) / 1000));
 return sec < 60 ? sec + 's' : Math.floor(sec / 60) + 'm ' + (sec % 60) + 's';
}
function hostAgentActivity(agent, childPeer) {
 if (childPeer) {
  const ca = peerActivity(childPeer);
  if (ca.state === 'working' || ca.state === 'waiting') return ca;
 }
 const st = text(agent && agent.activity);
 if (st === 'working' || st === 'waiting') {
  return {state:st,label:st === 'waiting' ? t('승인대기','Waiting') : t('작업중','Working'),detail:text(agent.activity_detail) || (st === 'waiting' ? t('승인/입력 대기','Awaiting approval') : t('작업중','Working')),since:Date.parse(agent.activity_updated_at) || 0,explicit:true};
 }
 return {state:'idle',label:'',detail:'',since:0};
}
/** `roomId` matters for HubBot only: its work belongs to rooms, where the hub says which. */
function peerActivity(peer, roomId = '') {
 // Without the live stream nobody knows whether a bot still works.
 if (!peer || isHuman(peer) || (typeof live !== 'undefined' && !live)) return {state:'idle',label:'',detail:'',since:0};
 // HubBot is a built-in node, not a broker peer: read its dedicated snapshot instead of
 // relying on peer status fields (works even on older hubs without activity_updated_at).
 if (isHubBot(peer)) {
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  if (!hb || hb.online === false) return {state:'idle',label:'',detail:'',since:0};
  const raw = hb.activity_updated_at;
  const since = (typeof raw === 'number' && raw > 0) ? raw : (Date.parse(raw) || 0);
  const elsewhere = roomId && Array.isArray(hb.working_rooms) && !hb.working_rooms.includes(roomId);
  if (hb.activity === 'working' && !elsewhere) return {state:'working',label:t('작업중','Working'),detail:text(hb.activity_detail) || t('작업중','Working'),since,explicit:true};
  const hbReason = normalizePresenceReason(peer.presence_reason) || deriveHubBotPresenceReason(hb);
  if (hbReason) return {state:'idle',label:'',detail:presenceReasonLabel(hbReason),since:0,presence_reason:hbReason,presence:true};
  return {state:'idle',label:'',detail:'',since:0};
 }
 if (!online(peer) || isHuman(peer)) return {state:'idle',label:'',detail:'',since:0};
 if (isHost(peer)) {
  const kids = hostChildren(peer.id), childByAgent = new Map(kids.map(c => [text(c.agent_id),c]));
  const activeWorking = [], activeWaiting = [];
  let earliest = 0;
  const seenAgentIds = new Set();
  for (const agent of Array.isArray(peer.agents) ? peer.agents : []) {
   const aid = text(agent && agent.id);
   if (aid) seenAgentIds.add(aid);
   const aa = hostAgentActivity(agent, childByAgent.get(aid) || null);
   if (aa.state === 'waiting') { activeWaiting.push(text(agent.name || aid)); if (aa.since && (!earliest || aa.since < earliest)) earliest = aa.since; }
   else if (aa.state === 'working') { activeWorking.push(text(agent.name || aid)); if (aa.since && (!earliest || aa.since < earliest)) earliest = aa.since; }
  }
  for (const child of kids) {
   if (seenAgentIds.has(text(child.agent_id))) continue;
   const ca = peerActivity(child);
   if (ca.state === 'waiting') { activeWaiting.push(peerLabel(child)); if (ca.since && (!earliest || ca.since < earliest)) earliest = ca.since; }
   else if (ca.state === 'working') { activeWorking.push(peerLabel(child)); if (ca.since && (!earliest || ca.since < earliest)) earliest = ca.since; }
  }
  const explicit = text(peer.activity);
  if (activeWaiting.length > 0 || explicit === 'waiting') {
   const names = activeWaiting.concat(activeWorking);
   return {state:'waiting',label:t('승인대기','Waiting'),detail:names.length ? (t('승인대기: ','Waiting: ') + names.slice(0,2).join(', ') + (names.length > 2 ? ' +' + (names.length - 2) : '')) : (text(peer.activity_detail) || t('승인/입력 대기','Awaiting approval')),since:earliest || Date.parse(peer.activity_updated_at) || 0};
  }
  if (activeWorking.length > 0 || explicit === 'working') {
   return {state:'working',label:t('작업중','Working'),detail:activeWorking.length ? (t('작업중: ','Working: ') + activeWorking.slice(0,2).join(', ') + (activeWorking.length > 2 ? ' +' + (activeWorking.length - 2) : '')) : (text(peer.activity_detail) || t('작업중','Working')),since:earliest || Date.parse(peer.activity_updated_at) || 0};
  }
  return {state:'idle',label:'',detail:'',since:0};
 }
 const explicit = text(peer.activity);
 const presence = normalizePresenceReason(peer.presence_reason);
 const presenceText = presence ? presenceReasonLabel(presence) : '';
 if (explicit === 'waiting' || explicit === 'working') {
  const out = {state:explicit,label:explicit === 'waiting' ? t('승인대기','Waiting') : t('작업중','Working'),detail:text(peer.activity_detail) || (explicit === 'waiting' ? t('승인/입력 대기','Awaiting approval') : t('작업중','Working')),since:Date.parse(peer.activity_updated_at) || 0,explicit:true};
  if (presence) {
   out.detail = presenceText;
   out.presence_reason = presence;
   out.presence = true;
  }
  return out;
 }
 if (presence) {
  return {state:'idle',label:'',detail:presenceText,since:0,presence_reason:presence,presence:true};
 }
 // Fallback inference when a daemon has not pushed explicit /activity yet:
 // delivered instruction within the last 3m with no subsequent reply from this peer.
 const msgs = displayed && Array.isArray(displayed.recent_messages) ? displayed.recent_messages : [];
 let lastInMs = 0, lastOutMs = 0;
 for (const m of msgs) {
  if (!m) continue;
  const ms = Date.parse(m.sent_at) || 0;
  if (!ms) continue;
  const toId = linkEndpointId(m.to_id), fromId = linkEndpointId(m.from_id);
  if (toId === peer.id && delivered(m) && ms > lastInMs) lastInMs = ms;
  if (fromId === peer.id && ms > lastOutMs) lastOutMs = ms;
 }
 if (lastInMs && (Date.now() - lastInMs) < INFERRED_WORK_WINDOW_MS && lastOutMs < lastInMs) {
  return {state:'working',label:t('작업중','Working'),detail:t('응답 대기중','Awaiting reply'),since:lastInMs,inferred:true};
 }
 return {state:'idle',label:'',detail:'',since:0};
}
let hostPopoverState = {hostId:'',returnFocus:null};
function closeHostPopover(restoreFocus = true) {
 const popover = $('hostPopover');
 if (!popover || popover.hidden) return;
 popover.hidden = true;
 const target = restoreFocus ? hostPopoverState.returnFocus : null;
 hostPopoverState = {hostId:'',returnFocus:null};
 if (target && typeof target.focus === 'function' && document.contains(target)) target.focus();
}
function renderHostPopoverContent() {
 const host = peers().find(p => p.id === hostPopoverState.hostId && isHost(p));
 if (!host) { closeHostPopover(false); return; }
 const title = $('hostPopoverTitle'), meta = $('hostPopoverMeta'), list = $('hostPopoverList'), foot = $('hostPopoverFoot');
 const isLive = online(host), agents = Array.isArray(host.agents) ? host.agents : [];
 const children = hostChildren(host.id), childByAgent = new Map(children.map(c => [text(c.agent_id),c]));
 title.replaceChildren();
 const dot = el('i','kt-peer-dot'); dot.style.background = isLive ? 'var(--live-dot)' : 'var(--dead-dot)';
 title.append(dot,document.createTextNode(peerLabel(host)),el('span',isLive ? 'badge ok' : 'badge off',isLive ? 'ON' : 'OFF'));
 if (peerUpdateAttention(host)) {
  const updBtn = el('button','badge warn update',peerUpdateBadgeLabel(host));
  updBtn.type = 'button';
  updBtn.title = peerVersionLabel(host) + ' · ' + t('클릭해 1클릭 업데이트', 'Click for 1-click update');
  updBtn.addEventListener('click',event => { event.stopPropagation(); closeHostPopover(false); openPeerUpdateDialog(host); });
  title.append(updBtn);
 }
 const act = peerActivity(host);
 if (act.state === 'working' || act.state === 'waiting') title.append(el('span','act-badge ' + act.state,act.label));
 meta.textContent = t(agents.length + '개 하위 에이전트 · ' + (isLive ? '온라인' : '오프라인'), agents.length + ' sub-agents · ' + (isLive ? 'Online' : 'Offline'));
 list.replaceChildren();
 if (!agents.length) {
  list.append(el('p','empty',t('이 서버에서 보고된 하위 에이전트가 없습니다.', 'No sub-agents reported by this host.')));
 } else {
  const sorted = agents.slice().sort((a,b) => {
   const aa = hostAgentActivity(a, childByAgent.get(text(a.id)) || null);
   const ab = hostAgentActivity(b, childByAgent.get(text(b.id)) || null);
   const ba = aa.state === 'waiting' ? 0 : (aa.state === 'working' ? 1 : 2);
   const bb = ab.state === 'waiting' ? 0 : (ab.state === 'working' ? 1 : 2);
   if (ba !== bb) return ba - bb;
   const ra = childByAgent.has(text(a.id)) ? 0 : 1, rb = childByAgent.has(text(b.id)) ? 0 : 1;
   return ra - rb || text(a.name || a.id).localeCompare(text(b.name || b.id));
  });
  for (const agent of sorted) {
   const aid = text(agent.id), aname = text(agent.name || aid);
   const childPeer = childByAgent.get(aid) || null;
   const agAct = hostAgentActivity(agent, childPeer);
   const isAgBusy = agAct.state === 'working' || agAct.state === 'waiting';
   const row = el('div','host-agent-row');
   const info = el('div','host-agent-info');
   const nameLine = el('div','host-agent-name');
   const adot = el('i','kt-peer-dot');
   adot.style.background = agAct.state === 'waiting' ? 'var(--amber)' : (agAct.state === 'working' ? 'var(--cyan)' : (childPeer ? (online(childPeer) ? 'var(--live-dot)' : 'var(--dead-dot)') : 'var(--border)'));
   nameLine.append(adot,el('span','',aname));
   if (isAgBusy) nameLine.append(el('span','act-badge ' + agAct.state,agAct.label));
   if (!childPeer) nameLine.append(el('span','badge',t('미등록','Unregistered')));
   const subParts = [];
   if (isAgBusy && agAct.detail && agAct.detail !== agAct.label) subParts.push(agAct.detail);
   subParts.push(childPeer ? (text(childPeer.alias || childPeer.id) + ' · ' + aid) : aid);
   info.append(nameLine,el('div','host-agent-id',subParts.join(' · ')));
   const acts = el('div','host-agent-acts');
   if (childPeer) {
    const chatBtn = el('button','chat-launch',t('💬 대화','💬 Chat'));
    chatBtn.type = 'button';
    chatBtn.addEventListener('click',() => { closeHostPopover(false); openMessengerRoom('direct:' + childPeer.id); });
    acts.append(chatBtn);
   } else if (isLive) {
    const regBtn = el('button','',t('+ 등록','+ Register'));
    regBtn.type = 'button';
    regBtn.title = t('이 에이전트를 허브에 봇으로 등록해 1:1 대화를 엽니다', 'Register this agent as a hub bot for 1:1 chat');
    regBtn.addEventListener('click',async () => {
     regBtn.disabled = true; status('hostPopoverStatus','');
     try {
      const prefix = text(host.alias || host.id).trim();
      const rawSuffix = aname && /^[\p{L}\p{N}][\p{L}\p{N}._@ -]{0,63}$/u.test(aname) ? aname : aid;
      const suffix = text(rawSuffix).replace(/[^\p{L}\p{N}.@_-]+/gu, '-').replace(/^-+|-+$/g, '') || 'agent';
      await api('/api/peers',{method:'POST',body:JSON.stringify({kind:'openbot',host_id:host.id,agent_id:aid,alias:(prefix + '-' + suffix).slice(0,64),role:'openbot'})});
      await refresh();
      renderHostPopoverContent();
     } catch (error) { status('hostPopoverStatus',error.message); regBtn.disabled = false; }
    });
    acts.append(regBtn);
   }
   row.append(info,acts);
   list.append(row);
  }
 }
 foot.textContent = t('봇 등록 ' + children.length + ' / 전체 ' + agents.length, 'Registered ' + children.length + ' / ' + agents.length + ' total');
}
function openHostPopover(hostId, clientX, clientY) {
 const popover = $('hostPopover'), canvas = document.querySelector('.canvas');
 if (!popover || !canvas) return;
 closePairPopover(false);
 status('hostPopoverStatus','');
 hostPopoverState = {hostId:text(hostId),returnFocus:document.activeElement};
 popover.hidden = false;
 renderHostPopoverContent();
 const rect = canvas.getBoundingClientRect(), x = clientX - rect.left, y = clientY - rect.top;
 const position = clampPopoverPosition(x,y,popover.offsetWidth || 360,popover.offsetHeight || 280,canvas.clientWidth,canvas.clientHeight,16);
 popover.style.left = (position.x + canvas.scrollLeft) + 'px';
 popover.style.top = (position.y + canvas.scrollTop) + 'px';
 $('hostPopoverClose').focus();
}
function refreshOpenHostPopover() {
 const popover = $('hostPopover');
 if (popover && !popover.hidden && hostPopoverState.hostId) renderHostPopoverContent();
}
function updateCanvasSubtitle() {
 const elSub = $('canvasSubtitle');
 const helpMeta = $('topoHelpHubMeta');
 if (!displayed) return;
 const hub = displayed.hub || {};
 const summary = text(hub.remote ? t('원격 허브','Remote hub') : t('로컬 허브','Local hub')) + ' · PORT ' + text(hub.port ?? '0');
 if (elSub) elSub.textContent = summary;
 if (helpMeta) helpMeta.textContent = summary;
}
function updateWorkingLight() {
 const activeLabels = [], seenAgentKeys = new Set();
 for (const bot of botPeers()) {
  const s = peerActivity(bot).state;
  if (s === 'working' || s === 'waiting') {
   activeLabels.push(peerLabel(bot));
   if (bot.host_id && bot.agent_id) seenAgentKeys.add(bot.host_id + ':' + bot.agent_id);
  }
 }
 // Built-in HubBot works without polluting botPeers(): it lights the same status LED.
 const hbLight = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 if (hbLight && hbLight.activity === 'working') activeLabels.push(text(hbLight.display_name) || t('허브봇','HubBot'));
 for (const host of hosts().filter(online)) {
  for (const agent of Array.isArray(host.agents) ? host.agents : []) {
   const key = host.id + ':' + text(agent && agent.id);
   if (seenAgentKeys.has(key)) continue;
   const st = text(agent && agent.activity);
   if (st === 'working' || st === 'waiting') {
    seenAgentKeys.add(key);
    activeLabels.push(text(agent.name || agent.id) + ' (' + peerLabel(host) + ')');
   }
  }
 }
 const activeTitle = activeLabels.length ? (t('활동중 (','Active (') + activeLabels.length + '): ' + activeLabels.join(', ')) : t('현재 작업 중인 에이전트 없음', 'No active agents right now');
 if ($('workingCount')) $('workingCount').textContent = activeLabels.length;
 if ($('workingLight')) {
  $('workingLight').classList.toggle('working', activeLabels.length > 0);
  $('workingLight').title = activeTitle;
 }
 if ($('workingDot')) $('workingDot').className = activeLabels.length > 0 ? 'dot working' : 'dot off';
 if ($('topoWorkingCount')) $('topoWorkingCount').textContent = activeLabels.length;
 if ($('topoWorkingDot')) $('topoWorkingDot').className = activeLabels.length > 0 ? 'dot working' : 'dot off';
 if ($('topoWorkingPill')) $('topoWorkingPill').title = activeTitle;
}
function render() {
 const data = displayed; if (!data) return;
 ensurePeerColors();
 if (selected && !peers().some(p => p.id === selected)) { selected = ''; fillEditor(); $('forceConfirm').hidden = true; syncSelectionControls(); }
 const stats = data.stats || {}, hub = data.hub || {};
 const allBots = botPeers(), onBots = allBots.filter(online), offBots = allBots.filter(p => !online(p));
 const managedBots = allBots.filter(managed);
 const queued = stats.messages_undelivered == null ? peers().reduce((sum,p) => sum + num(p.undelivered_count),0) : num(stats.messages_undelivered);
 const onlineTitle = onBots.length ? (t('온라인 (','Online (') + onBots.length + '): ' + onBots.map(peerLabel).join(', ')) : t('온라인 봇 없음', 'No online bots');
 const offlineTitle = offBots.length ? (t('오프라인 (','Offline (') + offBots.length + '): ' + offBots.map(peerLabel).join(', ')) : t('오프라인 봇 없음', 'No offline bots');
 if ($('onlineCount')) $('onlineCount').textContent = onBots.length;
 if ($('onlineLight')) { $('onlineLight').classList.toggle('online', onBots.length > 0); $('onlineLight').title = onlineTitle; }
 if ($('onlineDot')) $('onlineDot').className = onBots.length > 0 ? 'dot' : 'dot off';
 if ($('offlineCount')) $('offlineCount').textContent = offBots.length;
 if ($('offlineLight')) $('offlineLight').title = offlineTitle;
 if ($('topoOnlinePill')) $('topoOnlinePill').title = onlineTitle;
 if ($('topoOfflinePill')) $('topoOfflinePill').title = offlineTitle;
 if ($('topoAllPill')) $('topoAllPill').title = t('전체 봇 ' + allBots.length + '개 보기', 'Show all ' + allBots.length + ' bots');
 if ($('topoManagedPill')) $('topoManagedPill').title = t('등록된 봇 ' + managedBots.length + '개 보기', 'Show ' + managedBots.length + ' saved bots');
 $('queuedCount').textContent = queued;
 updateWorkingLight();
 $('queueLight').classList.toggle('warn', queued > 0); $('queueDot').className = queued > 0 ? 'dot warn' : 'dot off';
 if (typeof syncTopologyStatusCounts === 'function') {
  syncTopologyStatusCounts(onBots.length, num($('workingCount') && $('workingCount').textContent), offBots.length, queued, allBots.length, managedBots.length);
 }
 const velocity = num(stats.msg_per_min), scale = Math.max(60, Math.ceil(velocity / 60) * 60), ratio = velocity / scale;
 $('velocity').textContent = velocity.toLocaleString(undefined,{maximumFractionDigits:1}); $('gaugeScale').textContent = '/ ' + scale;
 $('velocityArc').setAttribute('stroke-dasharray', (ratio * 100) + ' 100');
 const angle = (160 + ratio * 220) * Math.PI / 180;
 $('needle').setAttribute('d', 'M40 36 L' + (40 + Math.cos(angle)*25) + ' ' + (36 + Math.sin(angle)*25));
 const rawRate = num(stats.delivery_rate); const rate = stats.delivery_rate == null ? null : Math.min(100, rawRate <= 1 ? rawRate * 100 : rawRate);
 $('deliveryRate').textContent = rate == null ? '—' : rate.toFixed(1) + '%'; $('deliveryBar').style.width = (rate || 0) + '%';
 if (rate == null) $('deliveryMeter').removeAttribute('aria-valuenow'); else $('deliveryMeter').setAttribute('aria-valuenow', rate);
 $('clients').textContent = 'SSE · ' + (num(hub.sse_peer_clients) + num(hub.sse_dashboard_clients)) + ' clients';
 $('peerTotal').textContent = t(peers().length + ' 세션', peers().length + ' sessions'); updateCanvasSubtitle();
 $('updated').textContent = t('갱신 ', 'Updated ') + relative(data.ts);
 renderOptions(); if (registerKind === 'openbot') renderOpenbotRegister(); renderPeers(); renderFlow(); renderSelectedMessages(); renderTopology(); refreshOpenPairPopover(); refreshOpenHostPopover(); updateUnreadBadge(); updateBoardBadge(); renderBoardIfOpen(); if (typeof onScheduleSnapshotUpdate === 'function') onScheduleSnapshotUpdate(displayed); renderMessengerIfOpen(); renderServiceGuideIfOpen(); renderOnboardingIfOpen(); renderInstallWizardIfOpen(); if (selected) refreshEditorLiveStatus(); renderMcpDialogIfOpen(); renderPeerUpdateIfOpen(); renderTelephonyIfOpen(); if (typeof syncHubBotUi === 'function') syncHubBotUi(); checkVoiceCallSnapshotReplies(); if (typeof renderActivityFeedIfOpen === 'function') renderActivityFeedIfOpen(); if (typeof updateActivityFeedBadge === 'function') updateActivityFeedBadge(); if (typeof renderGetStartedIfOpen === 'function') renderGetStartedIfOpen(); if (typeof renderHostCliManagerIfOpen === 'function') renderHostCliManagerIfOpen(); if (typeof renderOnboardingChecklistCard === 'function') renderOnboardingChecklistCard(); if (typeof renderHomeOverviewIfVisible === 'function') renderHomeOverviewIfVisible(); if (typeof refreshQueuePopoverIfOpen === 'function') refreshQueuePopoverIfOpen();
}
function renderOptions() {
 const select = $('flowPeer');
 if (select) {
  const options = [el('option','',t('전체 봇','All peers'))]; options[0].value = '';
  for (const peer of orderedPeers()) { const label = peerLabel(peer) + (isAgent(peer) ? ' (' + text(peer.alias || peer.id) + ')' : ''); const option = el('option','',label + ' · ' + (online(peer) ? 'online' : 'offline')); option.value = peer.id; options.push(option); }
  select.replaceChildren(...options);
 }
 syncSelectionControls();
}
function dedupePeerTags(rawTags) {
 const out = [];
 const seen = new Set();
 for (const item of Array.isArray(rawTags) ? rawTags : []) {
  if (!item) continue;
  const label = String(item.label || '').trim();
  if (!label) continue;
  const key = label.toLowerCase();
  if (seen.has(key)) continue;
  seen.add(key);
  out.push({ className: String(item.className || 'badge'), label });
 }
 return out;
}
function renderPeers() {
 renderDeletedPeers();
 const list = $('peerList'); list.replaceChildren(); const visible = filtered(); $('listCount').textContent = visible.length + ' of ' + peers().length;
 if (!visible.length) {
  const emptyWrap = el('div', 'empty');
  emptyWrap.append(el('p', '', displayed ? t('표시할 봇이 없습니다. 첫 봇을 연결해 보세요.', 'No peers match this view. Connect your first bot.') : t('봇 목록을 불러오는 중…', 'Waiting for peers…')));
  if (displayed) {
   const acts = el('div', 'empty-state-acts');
   const cta = el('button', 'empty-state-cta primary', t('+ 새 봇 연결', '+ Connect Bot'));
   cta.type = 'button';
   cta.addEventListener('click', () => openRegisterModal('peer'));
   const hbCta = createHubBotStartButton('primary');
   acts.append(cta);
   if (hbCta) acts.append(hbCta);
   emptyWrap.append(acts);
  }
  list.append(emptyWrap);
  return;
 }
 for (const peer of visible) {
  const child = isAgent(peer) && !!peer.host_id;
  const isDegraded = peerDegraded(peer);
  const backendErr = peerBackendError(peer);
  const reconnectBusy = peerReconnectInFlight.has(peer.id);
  const card = el('article','peer-card peer-card--compact' + (child ? ' child' : '') + (online(peer) ? '' : ' offline') + (peer.id === selected ? ' selected' : ''));
  const label = peerLabel(peer), alias = text(peer.alias || peer.id), shown = (child ? '↳ ' : '') + label + (isAgent(peer) && alias && alias !== label ? ' (' + alias + ')' : '');
  const summary = isHost(peer) ? [text(peer.summary).trim(), t(agentCount(peer) + '개 하위 봇', agentCount(peer) + ' sub-bots')].filter(Boolean).join(' · ') : text(peer.summary).trim();
  const detailTip = [peer.id, summary, text(peer.cwd).trim()].filter(Boolean).join(' · ');
  const button = el('button','select-peer');
  button.type = 'button';
  button.setAttribute('aria-label', 'Inspect ' + shown);
  if (detailTip) button.title = detailTip;
  button.addEventListener('click',() => selectPeer(peer.id));
  const head = el('header'), name = el('span','peer-name',shown), dot = el('i', isDegraded ? 'dot warn' : (online(peer) ? 'dot' : 'dot off'));
  dot.title = isDegraded ? (backendErr || t('API 끊김', 'API Degraded')) : (online(peer) ? t('온라인', 'Online') : t('오프라인', 'Offline'));
  const seen = el('span','peer-time',relative(peer.last_seen));
  seen.title = t('최근 활동', 'Last active') + ': ' + text(peer.last_seen);
  const cardAv = createBotAvatarEl(peer, 'sm');
  if (cardAv) head.append(cardAv, name, dot, seen);
  else head.append(name, dot, seen);
  button.append(head);
  card.append(button);
  const rawTags = [];
  if (isHost(peer)) rawTags.push({ className: 'badge host', label: 'host' });
  else if (isAgent(peer)) rawTags.push({ className: 'badge openbot', label: 'openbot' });
  else if (isService(peer)) {
   const sc = peer.service_config;
   rawTags.push({
    className: 'badge service',
    label: sc && sc.adapter === 'web'
     ? (sc.cloud_connected ? t('자체 연결됨', 'direct') : t('자체 연결', 'direct setup'))
     : (sc && sc.adapter === 'mcp' ? (sc.provider === 'pickle' ? 'HTTP API' : 'MCP') : ('service · ' + (sc ? sc.adapter : 'api'))),
   });
  }
  const roleLabel = text(peer.role || (isHost(peer) ? 'host' : isAgent(peer) ? 'openbot' : 'peer')).trim();
  if (roleLabel) rawTags.push({ className: 'badge', label: roleLabel });
  const uniqueTags = dedupePeerTags(rawTags);
  const badges = el('footer', 'peer-compact-meta');
  if (uniqueTags.length) {
   const primaryTag = uniqueTags[0];
   badges.append(el('span', primaryTag.className, primaryTag.label));
   if (uniqueTags.length > 1 && !isDegraded) {
    badges.append(el('span', uniqueTags[1].className, uniqueTags[1].label));
   }
  }
  const pendingCount = num(peer.undelivered_count);
  const unansweredBadge = peerUnansweredBadge(peer);
  let actionNode = null;
  if (isDegraded) {
   const degBadge = el('span','badge degraded-pill');
   degBadge.append(createKubaiIcon('alert', { size: 'sm' }), el('span', 'kub-lbl', t('API 끊김', 'API Degraded')));
   degBadge.title = backendErr || t('로컬 봇 API 연결이 끊겼습니다', 'Local bot API is unreachable');
   degBadge.setAttribute('aria-label', degBadge.textContent + (backendErr ? ': ' + backendErr : ''));
   actionNode = degBadge;
  } else if (peerUpdateAttention(peer)) {
   const updBtn = el('button','peer-update-btn',peerUpdateBadgeLabel(peer));
   updBtn.type = 'button';
   updBtn.title = peerVersionLabel(peer) + ' · ' + t('클릭해 1클릭 업데이트', 'Click for 1-click update');
   updBtn.addEventListener('click',event => { event.stopPropagation(); openPeerUpdateDialog(peer); });
   actionNode = updBtn;
  } else if (unansweredBadge) {
   actionNode = unansweredBadge;
  } else if (pendingCount > 0) {
   actionNode = el('span','badge warn',t(pendingCount + '건 대기', pendingCount + ' pending'));
  } else if (isMuted(peer)) {
   const mb = el('span','badge warn');
   mb.append(createKubaiIcon('pause', { size: 'sm' }), el('span', 'kub-lbl', t('일시정지','paused')));
   actionNode = mb;
  } else if (!online(peer) && peer.wake_hook && peer.wake_hook.configured) {
   const cdMs = peer.wake_hook.cooldown_until ? Date.parse(peer.wake_hook.cooldown_until) : 0;
   const inCd = Number.isFinite(cdMs) && cdMs > Date.now();
   const wakeLbl = inCd
    ? (new Intl.DateTimeFormat(lang === 'ko' ? 'ko-KR' : 'en-US', { hour:'2-digit', minute:'2-digit', hour12:false }).format(new Date(cdMs)) + t(' 자동깨움',' auto-wake'))
    : t('깨우기 가능','wakeable');
   const wb = el('span', inCd ? 'badge warn' : 'badge');
   wb.append(createKubaiIcon(inCd ? 'clock' : 'bolt', { size: 'sm' }), el('span', 'kub-lbl', wakeLbl));
   if (peer.wake_hook.last_detail) wb.title = peer.wake_hook.last_detail;
   actionNode = wb;
  } else if (isNotifyMuted(peer)) {
   const nb = el('span','badge notify-muted-badge');
   nb.append(createKubaiIcon('bell-off', { size: 'sm' }));
   nb.title = t('알림 꺼짐','Alerts muted');
   nb.setAttribute('aria-label', nb.title);
   actionNode = nb;
  }
  if (actionNode) badges.append(actionNode);
  if (badges.childNodes.length) card.append(badges);
  if (isDegraded && backendErr) {
   const errDetail = el('div', 'peer-degraded-detail', backendErr);
   errDetail.title = backendErr;
   card.append(errDetail);
  }
  if (isDegraded) {
   const recBar = el('div', 'peer-reconnect-bar');
   const probeBtn = el('button', 'peer-reconnect-btn');
   probeBtn.type = 'button';
   probeBtn.disabled = reconnectBusy;
   probeBtn.setAttribute('aria-busy', String(reconnectBusy));
   probeBtn.setAttribute('aria-label', t('연결 재점검', 'Probe Connection') + ' · ' + shown);
   probeBtn.append(createKubaiIcon('refresh', { size: 'sm' }), el('span', 'kub-lbl', t('연결 재점검', 'Probe Connection')));
   probeBtn.addEventListener('click', event => { event.stopPropagation(); void triggerPeerReconnect(peer.id, 'probe', probeBtn); });
   const restartBtn = el('button', 'peer-reconnect-btn danger');
   restartBtn.type = 'button';
   restartBtn.disabled = reconnectBusy;
   restartBtn.setAttribute('aria-busy', String(reconnectBusy));
   restartBtn.setAttribute('aria-label', t('브리지 재시작', 'Restart Bridge') + ' · ' + shown);
   restartBtn.append(createKubaiIcon('plug', { size: 'sm' }), el('span', 'kub-lbl', t('브리지 재시작', 'Restart Bridge')));
   restartBtn.addEventListener('click', event => { event.stopPropagation(); void triggerPeerReconnect(peer.id, 'restart', restartBtn); });
   recBar.append(probeBtn, restartBtn);
   card.append(recBar);
  }
  list.append(card);
 }
}
function renderDeletedPeers() {
 const card = $('deletedPeersCard'), list = $('deletedPeerList'), cnt = $('deletedPeersCount');
 if (!card || !list) return;
 const deleted = displayed && Array.isArray(displayed.deleted_peers) ? displayed.deleted_peers : [];
 card.hidden = deleted.length === 0;
 if (cnt) cnt.textContent = String(deleted.length);
 list.replaceChildren();
 for (const dp of deleted) {
  const item = el('article','peer-card offline');
  item.dataset.deletedPeerId = dp.id;
  const head = el('header');
  head.append(el('span','peer-name', text(dp.alias || dp.id)), el('span','badge off', text(dp.role || dp.kind || 'peer')));
  item.append(head, el('div','peer-id', dp.id + ' · ' + relative(dp.deleted_at)));
  if (text(dp.summary).trim()) item.append(el('p','',text(dp.summary)));
  const foot = el('footer');
  const restoreBtn = el('button','primary');
  restoreBtn.append(createKubaiIcon('refresh', { size: 'sm' }), el('span', 'kub-lbl', t('복구','Restore')));
  restoreBtn.type = 'button';
  restoreBtn.addEventListener('click',async () => {
   restoreBtn.disabled = true;
   try {
    await api('/api/peers/deleted/' + encodeURIComponent(dp.id) + '/restore', {method:'POST', body:'{}'});
    await refresh();
   } catch (err) {
    alert(err.message);
    restoreBtn.disabled = false;
   }
  });
  const purgeBtn = el('button','danger',t('영구 삭제','Purge'));
  purgeBtn.type = 'button';
  purgeBtn.addEventListener('click',async () => {
   purgeBtn.disabled = true;
   try {
    await api('/api/peers/deleted/' + encodeURIComponent(dp.id), {method:'DELETE'});
    await refresh();
   } catch { purgeBtn.disabled = false; }
  });
  foot.append(restoreBtn, purgeBtn);
  item.append(foot);
  list.append(item);
 }
}
function renderFlow() {
 const list = $('flowList'), panel = $('panel-flow'), top = panel.scrollTop;
 if (hasSelectionInside(list)) { deferredSelectionRenders.add('flow'); return; }
 list.replaceChildren();
 const peerId = $('flowPeer').value, undelivered = $('undeliveredOnly').checked;
 const messages = (displayed ? displayed.recent_messages : []).filter(m => (!peerId || m.from_id === peerId || m.to_id === peerId) && (!undelivered || !delivered(m))).slice().sort((a,b) => (Date.parse(b.sent_at)||0) - (Date.parse(a.sent_at)||0));
 if (!messages.length) list.append(el('p','empty','No messages match this conversation.'));
 for (const message of messages) {
  const item = el('article','flow-item' + (delivered(message) ? '' : ' queued'));
  const header = el('header');
  appendRouteNames(header,message.from_id,message.from_alias || 'System',message.to_id,message.to_alias || 'Unknown peer');
  item.append(header,el('p','',message.text));
  const files = attachmentList(message); if (files) item.append(files);
  const footer = el('footer'), time = el('time','',relative(message.sent_at)); time.title = text(message.sent_at); footer.append(el('span',delivered(message) ? 'badge ok' : 'badge warn',delivered(message) ? 'delivered' : 'queued'),el('span','badge',message.from_kind || 'peer'),time); item.append(footer); list.append(item);
 }
 panel.scrollTop = top;
}
function visibleClusterInfo(visible) {
 const visibleIds = new Set(visible.map(peer => peer.id)), children = new Map();
 for (const peer of visible) if (isAgent(peer) && peer.host_id && visibleIds.has(peer.host_id)) {
  if (!children.has(peer.host_id)) children.set(peer.host_id,[]);
  children.get(peer.host_id).push(peer);
 }
 const clusters = new Set(), lastChildren = new Set();
 for (const [hostId,list] of children.entries()) if (list.length) { clusters.add(hostId); lastChildren.add(list[list.length - 1].id); }
 return {children,clusters,lastChildren};
}
function clusterGapExtra(previous,next,info) {
 let extra = 0;
 if (info.clusters.has(next.id) && previous.host_id !== next.id) extra += .4;
 if (info.lastChildren.has(previous.id) && next.host_id !== previous.host_id) extra += .4;
 return extra;
}
function drawHostShells(layer,visible) {
 const info = visibleClusterInfo(visible);
 for (const host of visible.filter(isHost)) {
  const members = [host,...(info.children.get(host.id) || [])], points = members.map(peer => paths.get(peer.id)).filter(Boolean);
  if (!points.length) continue;
  const minX = Math.min(...points.map(point => point.x - 83)) - 14, maxX = Math.max(...points.map(point => point.x + 83)) + 14;
  const minY = Math.min(...points.map(point => point.y - 35)) - 14, maxY = Math.max(...points.map(point => point.y + 35)) + 14;
  const hostAlive = online(host);
  layer.append(svg('rect',{x:minX,y:minY,width:maxX-minX,height:maxY-minY,rx:14,class:'host-shell' + (hostAlive ? '' : ' offline'),style:(hostAlive ? 'stroke:' + paintColor(host) + ';stroke-opacity:.68;stroke-width:1.6' : 'stroke:var(--muted);stroke-opacity:.38;stroke-width:1.2') + ';stroke-dasharray:6 5','pointer-events':'none'}));
 }
}
function renderTopology() {
 const visible = topologyPeers(), count = visible.length;
 const root = $('topology');
 const transientSignals = signalLayer ? [...signalLayer.querySelectorAll('.transient-signal')] : [];
 const clusterInfo = visibleClusterInfo(visible), clusterCount = clusterInfo.clusters.size, totalSlots = Math.max(1,count + .8 * clusterCount);
 // Elliptical orbit matches the landscape canvas; camera fits tightly to actual node bounds instead of reserving phantom bubble margin.
 const radius = Math.max(230, totalSlots * 166 / (2*Math.PI)), rx = Math.round(radius * 1.18), ry = Math.round(radius * .84);
 const size = Math.max(rx, ry) * 2 + 640, center = size / 2;
 topologySize = size; topologyRadius = radius;
 if (displayed) pruneLayout(new Set(topologyPeers().map((p) => p.id)));
 root.replaceChildren(); paths = new Map(); autoPositions = new Map(); wireNodes = new Map(); signalNodes = new Map();
 const staticDefs = svg('defs'), cardClip = svg('clipPath',{id:'peerCardClip'});
 cardClip.append(svg('rect',{x:-82.3,y:-34.3,width:164.6,height:68.6,rx:10.3}));
 staticDefs.append(cardClip);
 const defs = svg('defs');
 linkPaintLayer = defs;
 root.append(staticDefs,defs,svg('ellipse',{cx:center,cy:center,rx,ry,fill:'none',class:'orbit-ring','stroke-dasharray':'3 10',opacity:'.75'}));
 const shells = svg('g',{class:'host-shells'}), wires = svg('g'), links = pairLinks === 'on' ? svg('g',{class:'pair-links'}) : null, flow = svg('g'), directFlows = svg('g',{class:'direct-flows'}), nodes = svg('g'), bubbleNodes = messageBubbles === 'on' ? svg('g',{class:'message-bubbles'}) : null;
 signalLayer = flow; flowLayer = directFlows; linkLayer = links; bubbleLayer = bubbleNodes; flow.append(...transientSignals);
 root.append(shells,wires); if (links) root.append(links); root.append(flow,nodes,directFlows); if (bubbleNodes) root.append(bubbleNodes);
 const active = new Set(); for (const edge of displayed ? displayed.topology_edges : []) { const age = Date.now() - Date.parse(edge.last_sent_at); if (num(edge.count) && age >= 0 && age < 60000) { const from = linkEndpointId(edge.from_id), to = linkEndpointId(edge.to_id); if (from !== to) { active.add(from); active.add(to); } } }
 let slot = 0;
 visible.forEach((peer,index) => {
  if (index) slot += 1 + clusterGapExtra(visible[index - 1],peer,clusterInfo);
  const angle = -Math.PI/2 + slot * 2*Math.PI/totalSlots, autoX = center + Math.cos(angle)*rx, autoY = center + Math.sin(angle)*ry;
  autoPositions.set(peer.id,{x:autoX,y:autoY});
  const position = positionWithLayout(autoX,autoY,layout[peer.id],center,Math.max(ry * .55,165)), x = position.x, y = position.y;
  const d = wirePath(x,y,center);
  paths.set(peer.id,{x,y,d,center});
  // Explicit registration keeps HubBot addressed by the same live `paths` map that
  // topology_edges, drawPairLinks(), drawFlows() and layoutBubbles() resolve against.
  if (isHubBot(peer)) paths.set('hubbot',{x,y,d,center});
  const isActive = active.has(peer.id);
  const label = peerLabel(peer), alias = text(peer.alias || peer.id), host = isAgent(peer) ? peers().find(p => p.id === peer.host_id) : null;
  const isLive = online(peer), statusText = isLive ? 'online' : 'offline', color = isHubBot(peer) ? 'var(--teal)' : paintColor(peer);
  if (!isHost(peer)) {
   const wireStyle = isLive ? 'fill:none;stroke:' + color + ';stroke-opacity:.88' : 'fill:none;stroke:var(--muted);stroke-opacity:.52';
   const wire = addInteractivePath(wires,{d,class:'wire' + (!isLive ? ' offline' : '') + (isActive ? ' traffic' : ''),'data-peer':peer.id,style:wireStyle},label + ' ↔ Broker Hub · ' + statusText);
   wireNodes.set(peer.id,wire);
   if (isActive) { const signal = svg('path',{d,class:'signal' + (motion === 'pulse' ? ' pulse' : '')}); signalNodes.set(peer.id,signal); flow.append(signal); }
  }
  const sub = isHubBot(peer) ? ('HubBot · ' + hubBotModeLabel(hubBotSnapshot())) : (isAgent(peer) ? text(host ? host.alias || host.id : peer.host_id || 'unknown') : (isHost(peer) ? 'host · ' + agentCount(peer) + ' agents' : (isService(peer) && peer.service_config ? (text(peer.service_config.provider || peer.service_config.adapter) + (peer.service_config.adapter === 'api' && peer.service_config.model ? ' · ' + text(peer.service_config.model) : (peer.service_config.adapter === 'web' ? ' · ' + (peer.service_config.cloud_connected ? t('자체 연결됨','direct') : t('자체 연결','direct setup')) : ''))) : text(peer.role || 'peer'))));
  const act = peerActivity(peer), isWorking = act.state === 'working', isWaiting = act.state === 'waiting', isBusy = isWorking || isWaiting;
  const topoPresenceDetail = act.presence_reason ? text(act.detail).trim() : '';
  const openNodeChat = () => { if (isHubBot(peer)) openMessengerRoom('direct:hubbot'); else if (isHuman(peer)) openMessengerRoom(activeRoomId === 'history' ? 'all' : (activeRoomId || 'all')); else if (!isHost(peer)) openMessengerRoom('direct:' + peer.id); else { const rep = hostChildren(peer.id)[0]; openMessengerRoom(rep ? 'direct:' + rep.id : 'all'); } };
  const activateNode = event => {
   if (isHubBot(peer)) { openMessengerRoom('direct:hubbot'); return; }
   if (isHost(peer)) {
    const rect = group.getBoundingClientRect();
    const cx = event && Number.isFinite(event.clientX) && event.clientX > 0 ? event.clientX : rect.left + rect.width / 2;
    const cy = event && Number.isFinite(event.clientY) && event.clientY > 0 ? event.clientY : rect.top + rect.height / 2;
    openHostPopover(peer.id,cx,cy);
    if (!inspectorCollapsed) selectPeer(peer.id);
    return;
   }
   if (isHuman(peer) || inspectorCollapsed) openNodeChat();
   else selectPeer(peer.id);
  };
  const group = svg('g',{class:'peer-node' + (isHuman(peer) ? ' human' : '') + (isHubBot(peer) ? ' hubbot' : '') + (!isLive ? ' offline' : '') + (isWorking ? ' working' : '') + (isWaiting ? ' waiting' : '') + (peer.id === selected ? ' selected topo-highlighted' : ''),transform:'translate('+x+' '+y+')',role:'button',tabindex:'0','aria-label':(isHost(peer) ? 'Agents on ' : (isHubBot(peer) || isHuman(peer) || inspectorCollapsed ? 'Chat with ' : 'Inspect ')) + label + ' (' + (isBusy ? act.label : (topoPresenceDetail || statusText)) + ')','data-peer':peer.id,'data-act-state':act.state});
  const tip = (isAgent(peer) ? label + ' · ' + alias + ' · ' + text(peer.id) : label + ' · ' + text(peer.id)) + ' · ' + (isBusy ? act.label + (act.detail ? ' (' + act.detail + ')' : '') : (topoPresenceDetail || statusText));
  const parts = [svg('title',{},tip),svg('rect',{x:-83,y:-35,width:166,height:70,rx:11,class:'card-shell'}),svg('rect',{x:-83,y:-35,width:5,height:70,'clip-path':'url(#peerCardClip)',class:'peer-accent',style:'fill:' + (isHuman(peer) ? 'var(--amber)' : color) + (isHost(peer) ? ';fill-opacity:.7' : '')})];
  const nodeAv = resolveBotAvatar(peer);
  if (nodeAv) {
   const topoSlimeState = resolvePeerSlimeState(peer, { state: !isLive ? 'offline' : (isBusy ? 'busy' : 'online') });
   // HubBot nodes show the Concept A portrait; every other bot keeps the slime engine.
   parts.push(isHubBot(peer)
    ? renderHubBotTopologyConceptA(staticDefs)
    : renderTopologySlime(staticDefs, nodeAv.character, nodeAv.color, topoSlimeState, peer.id, { shape: nodeAv.shape }));
   if (isBusy) parts.push(svg('circle',{cx:-42,cy:13.5,r:4,class:'status-ping ' + act.state}));
   parts.push(svg('circle',{cx:-42,cy:13.5,r:4,class:'status-dot ' + (isLive ? 'online' : 'offline'),style:isWaiting ? 'fill:var(--amber)' : (isWorking ? 'fill:var(--cyan)' : '')}),svg('text',{x:-34,y:-10,class:'title',style:'fill:' + color + (isHost(peer) ? ';fill-opacity:.9' : '')},clipText(label,14)),svg('text',{x:-34,y:7,class:'sub','data-act-sub':'1'},clipText(isBusy ? (act.detail + (act.since ? ' · ' + formatElapsed(act.since) : '')) : (topoPresenceDetail || sub),16)));
   if (isHost(peer)) parts.push(svg('text',{x:-34,y:23,class:'sub'},clipText(isBusy ? t('에이전트 보기','click agents') : t('클릭해 에이전트 보기','click for agents'),isBusy ? 10 : 12)));
   else parts.push(svg('text',{x:-34,y:23,class:'sub'},clipText(isHubBot(peer) ? sub : (isAgent(peer) ? alias : peer.id),isBusy ? 10 : 12)));
  } else {
   if (isBusy) parts.push(svg('circle',{cx:-64,cy:-12,r:4,class:'status-ping ' + act.state}));
   parts.push(svg('circle',{cx:-64,cy:-12,r:4,class:'status-dot ' + (isLive ? 'online' : 'offline'),style:isWaiting ? 'fill:var(--amber)' : (isWorking ? 'fill:var(--cyan)' : '')}),svg('text',{x:-52,y:-8,class:'title',style:'fill:' + (isHuman(peer) ? 'var(--amber)' : color) + (isHost(peer) ? ';fill-opacity:.9' : '')},clipText(isHuman(peer) ? '★ ' + label : label,16)),svg('text',{x:-64,y:10,class:'sub','data-act-sub':'1'},clipText(isHuman(peer) ? (alias + ' · operator') : (isBusy ? (act.detail + (act.since ? ' · ' + formatElapsed(act.since) : '')) : (topoPresenceDetail || sub)),20)));
   if (isHost(peer)) parts.push(svg('text',{x:-64,y:25,class:'sub'},clipText(isBusy ? t('에이전트 보기','click agents') : t('클릭해 에이전트 보기','click for agents'),isBusy ? 12 : 16)));
   else parts.push(svg('text',{x:-64,y:25,class:'sub'},clipText(isHubBot(peer) ? sub : (isHuman(peer) ? t('클릭해 대화','click to chat') : (isAgent(peer) ? alias : peer.id)),isBusy ? 12 : 15)));
  }
  const pillClass = isBusy ? act.state : (isLive ? 'online' : 'offline');
  const pillText = isHuman(peer) ? t('나','ME') : (isBusy ? act.label : (isLive ? 'ON' : 'OFF'));
  const pillW = isBusy ? (lang === 'en' ? 52 : 46) : 31, pillX = 76 - pillW;
  parts.push(svg('rect',{x:pillX,y:13,width:pillW,height:15,rx:4,class:'state-pill-bg ' + pillClass}),svg('text',{x:pillX + pillW / 2,y:23.5,'text-anchor':'middle',class:'state-pill-text ' + pillClass},pillText));
  group.append(...parts);
  if (num(peer.undelivered_count)) { group.append(svg('rect',{x:47,y:-45,width:42,height:20,rx:7,class:'queue-pill-bg'}),svg('text',{x:68,y:-31,'text-anchor':'middle',class:'queue-pill-text'},Math.min(num(peer.undelivered_count),999))); }
  group.addEventListener('click',event => { if ((suppressClick.id === peer.id || suppressClick.id === '*') && Date.now() < suppressClick.until) return; activateNode(event); });
  group.addEventListener('dblclick',() => { closeHostPopover(false); openNodeChat(); });
  group.addEventListener('keydown',event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); activateNode(null); } });
  group.addEventListener('pointerenter',ev => { highlightPeerLinks(peer.id); if (typeof showTopoTooltip === 'function') showTopoTooltip(peer, ev); });
  group.addEventListener('pointermove',ev => { if (typeof showTopoTooltip === 'function') showTopoTooltip(peer, ev); });
  group.addEventListener('pointerleave',() => { clearPathEmphasis(); if (typeof hideTopoTooltip === 'function') hideTopoTooltip(); });
  group.addEventListener('contextmenu',ev => { if (typeof openTopoContextMenu === 'function') openTopoContextMenu(peer, ev); });
  nodes.append(group);
 });
 drawHostShells(shells,visible);
 topologyBounds = computeContentBounds(paths.values(),center);
 camera = cameraForRender(camera,atFit,size);
 applyCamera();
 const hub = displayed ? displayed.hub || {} : {}, stats = displayed ? displayed.stats || {} : {};
 root.append(svg('circle',{cx:center,cy:center,r:99,class:'hub-ring' + (live ? ' live' : ''),id:'hubRing'}),svg('circle',{cx:center,cy:center,r:88,class:'hub-shell'}),svg('circle',{cx:center,cy:center,r:78,fill:'none',class:'hub-inner'}),svg('text',{x:center,y:center-28,'text-anchor':'middle',class:'hub-sub'},'PORT '+text(hub.port ?? '—')+' / '+(hub.remote ? 'REMOTE' : 'LOCAL')),svg('text',{x:center,y:center-2,'text-anchor':'middle',class:'hub-title'},'Broker Hub'),svg('text',{x:center,y:center+28,'text-anchor':'middle',class:'hub-count'},num(stats.messages_total).toLocaleString()),svg('text',{x:center,y:center+48,'text-anchor':'middle',class:'hub-sub'},'TOTAL MESSAGES'));
 if (!count) root.append(svg('text',{x:center,y:center+155,'text-anchor':'middle',class:'hub-sub'},displayed ? 'No peers in this view' : 'Waiting for the broker…'));
 drawPairLinks(); drawBubbles(); drawFlows();
 $('visibleCount').textContent = t('봇 ' + count + '개 표시 중', count + ' bots visible');
 if (typeof renderTopologyMinimap === 'function') renderTopologyMinimap();
 if (paused && root.pauseAnimations) root.pauseAnimations();
}
function appendArcEndpointDots(layer,arc,sourceColor,destinationColor) {
 layer.append(svg('circle',{cx:arc.sx,cy:arc.sy,r:3.5,class:'anchor-dot',style:'fill:' + destinationColor,'pointer-events':'none'}),svg('circle',{cx:arc.ex,cy:arc.ey,r:4,class:'anchor-dot',style:'fill:' + sourceColor,'pointer-events':'none'}));
}
function drawPairLinks() {
 if (!linkLayer) return;
 linkLayer.replaceChildren();
 if (linkPaintLayer) linkPaintLayer.replaceChildren();
 const models = buildPairLinkModels(displayed ? displayed.topology_edges : [],paths,Date.now(),displayName,relative);
 for (const [index, model] of models.entries()) {
  const sourceColor = colorForEndpoint(model.edge.from_id), destinationColor = colorForEndpoint(model.edge.to_id), paint = gradientPaintModel('link',index,model.arc,sourceColor,destinationColor);
  if (linkPaintLayer) appendGradientPaint(linkPaintLayer,paint);
  addInteractivePath(linkLayer,{d:model.arc.d,class:model.className,style:'fill:none;stroke:url(#' + paint.gradientId + ')','stroke-width':model.width.toFixed(2),'marker-end':'url(#' + paint.arrowId + ')','data-from':text(model.edge.from_id),'data-to':text(model.edge.to_id)},model.title);
  appendArcEndpointDots(linkLayer,model.arc,sourceColor,destinationColor);
  if (!model.badge) continue;
  const center = num(paths.get(text(model.edge.to_id)).center), position = linkBadgePosition(model.arc,center), badge = svg('g',{class:'link-badge ' + model.badge.kind,transform:'translate(' + position.x + ' ' + position.y + ')'});
  if (model.badge.kind === 'queued') badge.append(svg('rect',{x:-35,y:-10,width:70,height:20,rx:7,class:'queue-pill-bg'}),svg('text',{y:4,'text-anchor':'middle',class:'queue-pill-text'},model.badge.label));
  else badge.append(svg('text',{y:4,'text-anchor':'middle'},model.badge.label));
  linkLayer.append(badge);
 }
}
function pruneFlows() {
 const now = Date.now(), before = liveFlows.length;
 liveFlows = liveFlows.filter(flow => now - flow.at <= FLOW_LIFETIME).slice(0,8);
 return liveFlows.length !== before;
}
function pruneBubbles() {
 const now = Date.now(), before = bubbles.length;
 bubbles = bubbles.filter(bubble => now - bubble.at < BUBBLE_LIFETIME);
 return bubbles.length !== before;
}
function startFlowTimer() {
 if (flowTimer) return;
 flowTimer = setInterval(() => { pruneFlows(); pruneBubbles(); if (!paused) drawFlows(); drawBubbles(); renderLiveFlows(); },1000);
}
function flowBetween(message) {
 const names = flowNames(message), now = Date.now(); flowSeq += 1;
 const flow = {id:text(message.id || 'live-' + now + '-' + flowSeq),seq:flowSeq,from_id:text(message.from_id || ''),to_id:text(message.to_id || ''),from_name:names.from,to_name:names.to,label:names.label,text:flowPreview(message.text),sent_at:text(message.sent_at || ''),at:now};
 liveFlows = [flow,...liveFlows.filter(item => item.id !== flow.id && now - item.at <= FLOW_LIFETIME)].slice(0,8);
 startFlowTimer(); if (!paused) drawFlows(); renderLiveFlows();
}
function recordBubble(message) {
 if (messageBubbles !== 'on') return;
 const names = flowNames(message), now = Date.now(); bubbleSeq += 1;
 const rawId = text(message.id || 'bubble-' + now + '-' + bubbleSeq);
 const baseId = rawId.replace(/:(preview|again)$/, '');
 const fromEp = linkEndpointId(message.from_id), toEp = linkEndpointId(message.to_id), msgText = text(message.text);
 const sentMs = Date.parse(message.sent_at) || now;
 // Collapse fan-out broadcast messages (same sender + same text within 5s) into a single bubble instead of stacking duplicates.
 const dup = bubbles.find(item => {
  if (now - item.at >= BUBBLE_LIFETIME) return false;
  if (item.baseId === baseId) return true;
  return item.fromEp === fromEp && item.text === msgText && Math.abs((item.sentMs || item.at) - sentMs) <= 5000;
 });
 if (dup) {
  const targets = new Set(dup.targets || [dup.toEp].filter(Boolean));
  if (toEp) targets.add(toEp);
  const targetArr = [...targets];
  const mergedLabel = targetArr.length > 1 ? (names.from + ' → ' + t(targetArr.length + '명', targetArr.length + ' bots')) : names.label;
  const updated = {...dup, id:rawId, baseId, at:now, sentMs, targets:targetArr, label:mergedLabel};
  bubbles = [updated, ...bubbles.filter(item => item !== dup && now - item.at < BUBBLE_LIFETIME)].slice(0,12);
  startFlowTimer(); drawBubbles();
  return;
 }
 const bubble = {id:rawId,baseId,from_id:text(message.from_id || ''),to_id:text(message.to_id || ''),fromEp,toEp,targets:toEp ? [toEp] : [],text:msgText,sent_at:text(message.sent_at || ''),sentMs,at:now,label:names.label};
 bubbles = [bubble,...bubbles.filter(item => item.baseId !== baseId && now - item.at < BUBBLE_LIFETIME)].slice(0,12);
 startFlowTimer(); drawBubbles();
}
function drawBubbles() {
 if (!bubbleLayer) return;
 bubbleLayer.replaceChildren();
 const items = layoutBubbles(bubbles,paths,topologySize/2,topologySize,Date.now());
 for (const item of items) {
  const bubble = item.bubble, anchorName = displayName(item.anchor,item.anchor), preview = [...item.wrap.clean].slice(0,200).join('');
  const bubbleColor = colorForPeerId(linkEndpointId(bubble.from_id)) || themedColor(PEER_PALETTE[0]);
  const group = svg('g',{class:'message-bubble',transform:'translate(' + item.x + ' ' + item.y + ')',opacity:item.opacity.toFixed(3),role:'button',tabindex:'0','aria-label':'Inspect ' + anchorName});
  group.append(svg('title',{},bubble.label + '\n' + preview + '\n' + relative(bubble.sent_at)),svg('rect',{x:0,y:0,width:item.width,height:item.height,rx:9,class:'bubble-shell',style:'stroke:' + bubbleColor}),svg('text',{x:8,y:17,class:'bubble-title',style:'fill:' + bubbleColor},bubble.label));
  item.wrap.lines.forEach((line,index) => group.append(svg('text',{x:8,y:32 + index * 14,class:'bubble-text'},line)));
  group.addEventListener('click',() => selectPeer(item.anchor)); group.addEventListener('keydown',event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); selectPeer(item.anchor); } });
  bubbleLayer.append(group);
 }
}
function flowClock(flow) {
 const sent = Date.parse(flow.sent_at), stamp = Number.isFinite(sent) ? sent : flow.at, date = new Date(stamp);
 return [date.getHours(),date.getMinutes(),date.getSeconds()].map(part => String(part).padStart(2,'0')).join(':');
}
function drawFlows() {
 if (!flowLayer) return;
 flowLayer.replaceChildren();
 const now = Date.now(), reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
 for (const flow of liveFlows) {
  const age = now - flow.at, endpointFrom = linkEndpointId(flow.from_id), endpointTo = linkEndpointId(flow.to_id);
  if (age > FLOW_LIFETIME || !endpointFrom || !endpointTo || endpointFrom === endpointTo) continue;
  const from = paths.get(endpointFrom), to = paths.get(endpointTo);
  if (!from || !to) continue;
  const arc = flowArc(from,to), opacity = Math.max(0,.95 * (1 - age / FLOW_LIFETIME)).toFixed(3);
  const sourceColor = colorForEndpoint(endpointFrom), destinationColor = colorForEndpoint(endpointTo), paint = gradientPaintModel('live',flow.seq,arc,sourceColor,destinationColor);
  const group = svg('g',{class:'live-flow',opacity,'data-from':endpointFrom,'data-to':endpointTo}), paintDefs = svg('defs');
  appendGradientPaint(paintDefs,paint);
  group.append(paintDefs,svg('path',{d:arc.d,class:'flow-arc',style:'fill:none;stroke:url(#' + paint.gradientId + ')','marker-end':'url(#' + paint.arrowId + ')'}));
  appendArcEndpointDots(group,arc,sourceColor,destinationColor);
  const label = svg('g',{class:'flow-label',transform:'translate(' + arc.lx + ' ' + arc.ly + ')'});
  label.append(svg('text',{y:-2,'text-anchor':'middle',class:'route-label',style:'fill:' + sourceColor},clipText(flow.label,24)),svg('text',{y:12,'text-anchor':'middle',class:'sub'},clipText(flow.text,24)));
  group.append(label);
  let packet = null, animation = null;
  if (!reduced && age < 1500) {
   packet = svg('circle',{r:4,class:'packet-dot',opacity:'.95'}); animation = svg('animateMotion',{path:arc.d,dur:'1.2s',begin:'indefinite',fill:'freeze'});
   packet.append(animation); group.append(packet);
  }
  flowLayer.append(group);
  if (animation) { if (packet.isConnected) animation.beginElement(); setTimeout(() => packet.remove(),1300); }
 }
}
function renderLiveFlows() {
 const container = $('liveFlows'), list = $('liveFlowList'); if (!container || !list) return;
 const now = Date.now(), rows = liveFlows.filter(flow => now - flow.at <= FLOW_LIFETIME).slice(0,6);
 list.replaceChildren(); container.hidden = !rows.length;
 for (const flow of rows) {
  const age = now - flow.at, row = el('li','live-flow-row'), time = el('time','',flowClock(flow));
  if (flow.sent_at) time.dateTime = flow.sent_at;
  row.style.opacity = Math.max(0,.95 * (1 - age / FLOW_LIFETIME)).toFixed(3);
  const label = el('span','live-flow-label');
  appendRouteNames(label,flow.from_id,flow.from_name || 'System',flow.to_id,flow.to_name || 'Unknown');
  row.append(time,label,el('span','live-flow-preview','"' + clipText(flow.text,32) + '"'));
  list.append(row);
 }
}
function pulse(message) {
 if (paused) { deferredPulses = [...deferredPulses.slice(-49),message]; return; }
 if (!signalLayer || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
 // Paths contain numeric geometry only. No peer-provided identifier enters a URL.
 const fromId = linkEndpointId(message.from_id), toId = linkEndpointId(message.to_id);
 if (fromId && toId && fromId === toId) return;
 const from = wireNodes.has(fromId) ? paths.get(fromId) : null, to = wireNodes.has(toId) ? paths.get(toId) : null;
 const segments = [];
 if (from) segments.push({d:from.d, reverse:false});
 if (to) segments.push({d:to.d, reverse:true});
 for (const [index,segment] of segments.entries()) {
  const group = svg('g',{class:'transient-signal'}); const circle = svg('circle',{r:motion === 'pulse' ? 6 : 3,class:'packet-dot',opacity:'.95'});
  const animation = svg('animateMotion',{path:segment.d,dur:'.85s',begin:'indefinite',fill:'freeze',keyPoints:segment.reverse ? '1;0' : '0;1',keyTimes:'0;1',calcMode:'linear'});
  circle.append(animation); group.append(circle); signalLayer.append(group);
  const start = () => { if (group.isConnected) animation.beginElement(); };
  // Both legs are sequenced source → hub → destination; system messages start at hub.
  if (index && from) setTimeout(start,850); else start();
  setTimeout(() => group.remove(),index && from ? 1800 : 950);
 }
}
function replayDeferredLiveEffects() {
 const pendingEffects = deferredLiveEffects;
 deferredLiveEffects = [];
 for (const message of pendingEffects) {
  flowBetween(message);
  recordBubble(message);
  pulse(message);
 }
 const pending = deferredPulses;
 deferredPulses = [];
 pending.forEach(pulse);
}
function formBody(form) { return Object.fromEntries(new FormData(form).entries()); }
async function submit(form, statusId, task) { const buttons = [...form.querySelectorAll('button')]; buttons.forEach(button => button.disabled = true); status(statusId,''); try { await task(); } catch(error) { status(statusId,error.message); } finally { buttons.forEach(button => button.disabled = false); } }
async function syncAfterMutation(statusId) { try { await refresh(); } catch(error) { status(statusId,'Action saved, but refresh failed: '+error.message); } }
// Register modal: Kind=service registers a hub-hosted API/Webhook bot or default-browser web bot; Kind=openbot registers checked agents; Kind=peer adds an address-book entry.
let registerKind = 'service';
let lastAutoServicePreset = '';
const checkedAgents = new Map();
const SERVICE_PRESETS = {
 pickle: { adapter: 'mcp', provider: 'pickle', endpoint: '', model: '', alias: '앱봇', role: 'pickle', summary: '앱봇 (피클 · 부이 · iOS/Mac 앱 · 바로 연결)', driver: 'auto', keyPh: '' },
 mcp: { adapter: 'mcp', provider: 'mcp', endpoint: '', model: '', alias: 'AI앱봇', role: 'mcp', summary: 'AI 앱 연결 봇 (Claude · Cursor 등)', driver: 'auto', keyPh: '' },
 muse: { adapter: 'web', provider: 'muse', endpoint: 'https://muse.ai/', model: '', alias: 'Muse', role: 'muse', summary: 'Muse (muse.ai) cloud bot', driver: 'auto', keyPh: '' },
 grokbot: { adapter: 'web', provider: 'grokbot', endpoint: 'https://grok.com/bot', model: '', alias: 'GrokBot', role: 'grokbot', summary: 'GrokBot cloud host (multi-agent)', driver: 'auto', keyPh: '' },
 web: { adapter: 'web', provider: 'web', endpoint: 'https://', model: '', alias: 'CloudBot', role: 'web', summary: 'Cloud / web service bot', driver: 'auto', keyPh: '' },
 grok: { adapter: 'api', provider: 'grok', endpoint: 'https://api.x.ai/v1', model: 'grok-4', alias: 'xAI-Grok-API', role: 'grok-api', summary: 'xAI Grok REST API bot (hub-hosted)', driver: 'auto', keyPh: 'xai-...' },
 openai: { adapter: 'api', provider: 'openai', endpoint: 'https://api.openai.com/v1', model: 'gpt-4o-mini', alias: 'OpenAI-Bot', role: 'openai', summary: 'OpenAI-compatible API bot (hub-hosted)', driver: 'auto', keyPh: 'sk-...' },
 openrouter: { adapter: 'api', provider: 'openrouter', endpoint: 'https://openrouter.ai/api/v1', model: 'x-ai/grok-4', alias: 'OpenRouter-Bot', role: 'openrouter', summary: 'OpenRouter API bot (hub-hosted)', driver: 'auto', keyPh: 'sk-or-...' },
 webhook: { adapter: 'webhook', provider: 'webhook', endpoint: 'https://', model: '', alias: 'WebhookBot', role: 'webhook', summary: 'Custom HTTP Webhook bot (hub-hosted)', driver: 'auto', keyPh: 'Optional Bearer token' },
};
function shQuote(val) {
 const s = text(val);
 return "'" + s.replace(/'/g, "'\\''") + "'";
}
function cleanSnippetLine(value) {
 return text(value).replace(/[\r\n]+/g, ' ').trim();
}
// GitHub install/clone/doc URLs pinned to the hub release tag (v<server_version>), main only before first snapshot.
// ~/.peers-bridge paths and the 'peers-bridge' MCP key stay as-is for Go peers CLI compatibility.
const OPENHUBBOT_REPO = 'insightflo/openhubbot';
function openHubBotReleaseRef() {
 const ver = text(typeof displayed !== 'undefined' && displayed && displayed.server_version).trim();
 const m = /^v?(\d+\.\d+\.\d+)(?:[+-].*)?$/.exec(ver);
 return m ? 'v' + m[1] : 'main';
}
// Hub-served bundle download (BUNDLE_FILES in broker.remote-hub.ts: install.sh,
// hermes_*.py/yaml, peers_client.py, ...). /api/bundle/* needs the hub Bearer
// token, but it never touches argv: sed reads CLAUDE_PEERS_BROKER_AUTH from
// hub.env, escapes \ and " for curl's config syntax, and pipes a
// `header = "..."` line into `curl --config -`. With hub auth off there is no
// header to send, so a plain curl is emitted.
const HUB_ENV_FILE = '~/.peers-bridge/hub.env';
function hubBundleCurl(origin, name, outFile, hasAuth) {
 const url = shQuote(text(origin).replace(/\/+$/, '') + '/api/bundle/' + encodeURIComponent(name));
 const out = outFile ? ' -o ' + outFile : '';
 if (!hasAuth) return 'curl -fsSL' + out + ' ' + url;
 return "sed -n 's/[\\\\\"]/\\\\&/g;s/^CLAUDE_PEERS_BROKER_AUTH=\\(.*\\)$/header = \"Authorization: Bearer \\1\"/p' "
  + HUB_ENV_FILE + ' | curl -fsSL --config -' + out + ' ' + url;
}
// Legacy Hermes gateway plugin files, all served by the hub (hermes_* in BUNDLE_FILES).
function hermesLegacyBundleLines(origin, hasAuth) {
 const files = [['hermes_bridge.py', 'bridge.py'], ['hermes_init.py', '__init__.py'], ['hermes_schemas.py', 'schemas.py'], ['hermes_plugin.yaml', 'plugin.yaml']];
 return [
  '# Files come from this hub (/api/bundle); the token is read from ' + HUB_ENV_FILE + ', never placed on argv',
  ...(hasAuth ? ['test -r ' + HUB_ENV_FILE + ' &&'] : []),
  'mkdir -p ~/.hermes/plugins/claude_peers_bridge &&',
  'cd ~/.hermes/plugins/claude_peers_bridge &&',
  ...files.map(([name, out]) => hubBundleCurl(origin, name, out, hasAuth) + ' &&'),
  'python3 -m py_compile bridge.py && echo OK',
 ];
}
function openHubBotBlobUrl(path) {
 return 'https://github.com/' + OPENHUBBOT_REPO + '/blob/' + openHubBotReleaseRef() + '/' + path;
}
function openHubBotGitClone(dest) {
 const ref = openHubBotReleaseRef();
 return 'git clone ' + (ref === 'main' ? '' : '--branch ' + ref + ' ') + 'https://github.com/' + OPENHUBBOT_REPO + '.git ' + dest;
}
function stripBearerPrefix(value) {
 return cleanSnippetLine(value).replace(/^Bearer(?:\s+|$)/i, '');
}
function snippetHubToken(includeToken, tokenOverride) {
 // Explicit tokenOverride (arguments.length >= 2 && tokenOverride !== undefined)
 // completely bypasses effectiveMcpToken() so a peer-bound snippet can never
 // fall back to the master hub token on empty/null/whitespace input.
 if (arguments.length >= 2 && tokenOverride !== undefined) {
  if (tokenOverride === null) return '<YOUR_PEER_TOKEN>';
  const override = stripBearerPrefix(text(tokenOverride));
  if (!override) return '';
  if (includeToken) return override;
  return override.includes('<YOUR_HUB_TOKEN>') ? '<YOUR_HUB_TOKEN>' : '<YOUR_PEER_TOKEN>';
 }
 const activeTok = stripBearerPrefix(typeof effectiveMcpToken === 'function' ? effectiveMcpToken() : '');
 // Cookie-only session: the hub needs auth but there is no token to embed.
 if (!activeTok) return typeof hasHubAuthConfigured === 'function' && hasHubAuthConfigured() ? '<YOUR_HUB_TOKEN>' : '';
 return includeToken ? activeTok : '<YOUR_HUB_TOKEN>';
}
function hubAuthorizationValue(includeToken, tokenOverride) {
 const tok = arguments.length >= 2 ? snippetHubToken(includeToken, tokenOverride) : snippetHubToken(includeToken);
 return tok ? 'Bearer ' + tok : '';
}
function hubAuthPlaceholderHint(authVal) {
 const val = text(authVal);
 if (val.includes('<YOUR_PEER_TOKEN>'))
  return '# Replace <YOUR_PEER_TOKEN> with this bot dedicated token before running.\n';
 return val.includes('<YOUR_HUB_TOKEN>')
  ? '# Replace <YOUR_HUB_TOKEN> with your real hub token before running.\n'
  : '';
}
function tomlBasicString(value) {
 return text(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/[\r\n]+/g, ' ');
}
function buildClaudeCodeMcpCommand(baseUrl, authVal) {
 return 'claude mcp add --scope user --transport http peers-bridge "' + baseUrl + '"' + (authVal ? ' --header "Authorization: ' + authVal + '"' : '');
}
function buildCodexMcpConfig(baseUrl, authVal) {
 const lines = [
  '# ~/.codex/config.toml',
  '[mcp_servers.peers-bridge]',
  'url = "' + tomlBasicString(baseUrl) + '"',
 ];
 if (authVal) lines.push('http_headers = { Authorization = "' + tomlBasicString(authVal) + '" }');
 return lines.join('\n');
}
function buildGeminiAgyMcpSnippet(baseUrl, authVal) {
 const gemini = 'gemini mcp add --scope user --transport http peers-bridge "' + baseUrl + '"' + (authVal ? ' -H "Authorization: ' + authVal + '"' : '');
 const agy = 'agy mcp add ' + (authVal ? '--header "Authorization: ' + authVal + '" ' : '') + 'peers-bridge "' + baseUrl + '"';
 return [
  '# Gemini CLI (user scope)',
  gemini,
  '',
  '# Antigravity CLI (agy) — flags must come before the server name',
  agy,
 ].join('\n');
}
function buildUnifiedPeersLauncher(opts = {}, connectArgs = '') {
 const origin = cleanSnippetLine(opts.origin || location.origin || 'http://127.0.0.1:7899').replace(/\/+$/, '');
 const includeToken = !opts || opts.includeToken !== false;
 // Per-peer token contract (PR-4e):
 // - opts.token present: strictly bypass effectiveMcpToken(). null/undefined
 //   emit <YOUR_PEER_TOKEN>; empty/whitespace omit auth; non-empty uses the
 //   override (or <YOUR_PEER_TOKEN> when includeToken is false).
 // - opts.requirePeerToken === true without a non-empty opts.token: emit
 //   <YOUR_PEER_TOKEN>; never silently fall back to master.
 const hasTokenOpt = !!opts && Object.prototype.hasOwnProperty.call(opts, 'token');
 let tok;
 if (hasTokenOpt) {
  if (opts.token === null || opts.token === undefined) {
   tok = '<YOUR_PEER_TOKEN>';
  } else {
   const cleaned = stripBearerPrefix(text(opts.token));
   tok = cleaned ? snippetHubToken(includeToken, cleaned) : '';
  }
 } else if (opts && opts.requirePeerToken === true) {
  tok = '<YOUR_PEER_TOKEN>';
 } else {
  tok = snippetHubToken(includeToken);
 }
 const envLines = ['CLAUDE_PEERS_BROKER_URL=' + origin];
 if (tok) envLines.push('CLAUDE_PEERS_BROKER_AUTH=' + tok);
 const envPrintf = "printf '%s\\n' " + envLines.map(shQuote).join(' ') + ' > ~/.peers-bridge/hub.env';
 const lines = [
  '# 1) chmod hub.env before writing credentials; never pass a token on curl argv',
 ];
 if (tok === '<YOUR_HUB_TOKEN>') {
  lines.push('# Replace <YOUR_HUB_TOKEN> in the printf line below with your real hub token before running.');
 } else if (tok === '<YOUR_PEER_TOKEN>') {
  lines.push('# Replace <YOUR_PEER_TOKEN> in the printf line below with this bot dedicated token before running.');
 } else if (!tok) {
  lines.push('# Hub auth is off: CLAUDE_PEERS_BROKER_AUTH is intentionally omitted.');
 }
 lines.push(
  '# 2) Fetch install.sh from this hub (/api/bundle) and install the unified peers Go binary (install.sh reads hub.env or falls back to SHA-256-verified GitHub Releases)',
  '# 3) Every stage is chained with && so any failure stops before launch',
  'mkdir -p ~/.peers-bridge &&',
  'touch ~/.peers-bridge/hub.env &&',
  'chmod 600 ~/.peers-bridge/hub.env &&',
  envPrintf + ' &&',
  hubBundleCurl(origin, 'install.sh', '', !!tok) + ' | sh &&',
  'PEERS_BIN="$(command -v peers || echo "$HOME/.local/bin/peers")" &&',
  '"$PEERS_BIN" ' + cleanSnippetLine(connectArgs),
 );
 return lines.join('\n');
}
function buildCliBotAgentSnippet(opts = {}) {
 const cliNames = ['auto', 'claude', 'codex', 'gemini', 'agy', 'pi', 'opencode', 'grok'];
 const requestedCli = cleanSnippetLine(opts.cli || 'auto').toLowerCase();
 const cli = cliNames.includes(requestedCli) ? requestedCli : 'auto';
 const label = cleanSnippetLine(opts.label || 'Coding-CLI-Bot') || 'Coding-CLI-Bot';
 return buildUnifiedPeersLauncher(opts, 'connect --env-file ~/.peers-bridge/hub.env --cli ' + cli + ' --name ' + shQuote(label) + ' --setup-mcp');
}
