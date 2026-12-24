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
 syncKtmChipsVisibility();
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
  const showConfirm = Boolean(isTask && taskId && !isDoneTask);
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
 syncKtmChipsVisibility();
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
// --- Left Sidebar Bot Side-Chat Tree (Track 3): single-bot task rooms nest under the bot's 1:1 entry ---
const sideChatOpenBranchBotIds = new Set();
function sideChatOwningBotId(cfg) {
 if (!cfg || !cfg.isTaskRoom) return '';
 const task = cfg.task || null;
 const taskDirectRoom = text(task && task.room_id).trim();
 if (taskDirectRoom.startsWith('direct:')) {
  const pid = taskDirectRoom.slice(7);
  const p = peers().find(x => x.id === pid);
  if (p && !isHuman(p)) return pid;
 }
 if (Array.isArray(cfg.members) && cfg.members.length === 1) {
  const memberId = text(cfg.members[0]).trim();
  const p = memberId ? peers().find(x => x.id === memberId) : null;
  if (p && !isHuman(p)) return memberId;
 }
 return '';
}
// Mobile web "숨김 ON/OFF" toggle: reveal hidden rooms in the list (persisted in localStorage).
let showHiddenRooms = false;
try { showHiddenRooms = localStorage.getItem('peers_bridge.showHiddenRooms') === '1'; } catch {}
// Room list scroll preservation: while the user is actively scrolling/touching
// #ktmRoomList, periodic re-renders are deferred (chat transcript refresh continues
// uninterrupted) so refreshes never yank the list to the top. A ~1800ms grace window
// plus a single debounced flush re-renders once interaction settles. Explicit user
// actions pass { force: true } so their updates stay instant.
let ktmRoomListInteractingUntil = 0;
let ktmRoomListDeferredRender = false;
let ktmRoomListDeferredTimer = null;
const KTM_ROOM_LIST_GRACE_MS = 1800;
function markKtmRoomListInteracting() {
 ktmRoomListInteractingUntil = Date.now() + KTM_ROOM_LIST_GRACE_MS;
 if (ktmRoomListDeferredTimer !== null) clearTimeout(ktmRoomListDeferredTimer);
 ktmRoomListDeferredTimer = setTimeout(() => {
  ktmRoomListDeferredTimer = null;
  if (!ktmRoomListDeferredRender) return;
  ktmRoomListDeferredRender = false;
  ktmRoomListInteractingUntil = 0;
  renderMessengerSidebar({ force: true });
 }, KTM_ROOM_LIST_GRACE_MS);
}
{
 const roomListEl = $('ktmRoomList');
 if (roomListEl && !roomListEl.dataset.scrollGuard) {
  roomListEl.dataset.scrollGuard = '1';
  for (const type of ['scroll', 'touchstart', 'touchmove', 'pointerdown', 'wheel']) {
   roomListEl.addEventListener(type, markKtmRoomListInteracting, { passive: true });
  }
 }
}
function renderMessengerRooms(opts) {
 renderMessengerSidebar(opts);
}
function renderMessengerSidebar(opts) {
 if (!(opts && opts.force) && Date.now() < ktmRoomListInteractingUntil) {
  ktmRoomListDeferredRender = true;
  return;
 }
 const me = mePeer(), bots = botPeers(), list = $('ktmRoomList');
 $('ktmMeBanner').hidden = !!me;
 void hydrateHubBotNotifyMutedFromBroker();
 const allMsgs = messengerMessagePool();
 const roomIdx = buildRoomIndex(allMsgs);
 const peerById = new Map(peers().map(p => [p.id, p]));
 const pendingApprovals = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 const pendingApprovalsByRoom = new Map();
 for (const ap of pendingApprovals) {
  const roomId = resolveCanonicalApprovalRoomId(ap);
  if (roomId) pendingApprovalsByRoom.set(roomId, (pendingApprovalsByRoom.get(roomId) || 0) + 1);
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
  showHiddenRooms ? 1 : 0,
  archivedGroupRoomIds.size,
  archivedGroupRoomIdsList().join(','),
  showArchivedGroupRooms ? 1 : 0,
  hubBotSidebarSignature(hbSidebar),
  hubBotNotifyMutedState() ? 1 : 0,
  pendingApprovals.map(a => text(a.id) + ':' + text(a.source_room_id) + ':' + text(a.requester_id)).join(','),
  me ? me.id : '',
  allMsgs.length,
  allMsgs[0] ? (text(allMsgs[0].id) + ':' + allMsgs[0].delivered) : '',
  allMsgs.filter(m => !delivered(m)).length,
  ...customRooms.map(r => r.id + ':' + r.name + ':' + (r.bot_relay ? 1 : 0) + ':' + r.members.join(',')),
  ...taskRoomSorted.map(r => {
   const tk = taskForRoomId(r.id);
   return r.id + ':' + (tk ? (tk.status + ':' + text(tk.title) + ':' + text(tk.latest_update).slice(0, 30)) : '') + ':' + (r.is_ghost ? 1 : 0);
  }),
  ...peerRoomIds.map(rid => rid + ':' + text(peerRoomLatest.get(rid) && peerRoomLatest.get(rid).msg && peerRoomLatest.get(rid).msg.id)),
  ...bots.map(b => {
   const a = peerActivity(b);
   return b.id + ':' + peerLabel(b) + ':' + (online(b) ? 1 : 0) + ':' + (b ? (b.backend_status || '') + ':' + (b.backend_error || '') : '') + ':' + (isMuted(b) ? 1 : 0) + ':' + (isNotifyMuted(b) ? 1 : 0) + ':' + Math.floor(Number(b.unanswered_count) || 0) + ':' + a.state + ':' + a.detail + ':' + text(b.avatar_character) + ':' + text(b.avatar_shape) + ':' + text(b.avatar_color);
  }),
 ].join('|');
 if (list.dataset.renderSig === sidebarSig) return;
 list.dataset.renderSig = sidebarSig;
 if (typeof ktmRoomListFlipCapture === 'function') ktmRoomListFlipCapture();
 const prevScrollTop = list.scrollTop, prevScrollLeft = list.scrollLeft;
 list.replaceChildren();
 const renderRoomRow = (entry, rowParent = list) => {
  const { cfg, avKind, avLabel, avColor, isOnline, unreadCnt, subtitle, lastTime, activityState, typingList, notifyMuted, bot, pendingApprovals: apCnt, hasDraft } = entry;
  const isArchivedGroupRow = isGroupRoomArchived(cfg.id);
  const isUserPinned = !isArchivedGroupRow && pinnedRoomSet.has(cfg.id);
  const canPin = cfg.id !== 'all' && cfg.id !== 'history';
  const rowWrap = el('div', 'ktm-room-row-wrap' + (entry.sidebarMuted ? ' ktm-room-hidden-completed' : '') + (isArchivedGroupRow ? ' ktm-room-archived-group' : ''));
  // Mobile web top strip: only HubBot + pinned rooms stay visible when the drawer is collapsed.
  rowWrap.dataset.mobilePinned = String(cfg.id === HUBBOT_ROOM_ID || isUserPinned);
  const btn = el('button','ktm-room-item' + (activeRoomId === cfg.id ? ' active' : '') + (isOnline === false ? ' offline' : '') + ((entry.unreadCnt || 0) > 0 ? ' has-unread' : ''));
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
  btn.addEventListener('click',() => {
   if (ktmMobileRoomsOpen) setKtmMobileRoomsOpen(false);
   selectMessengerRoom(cfg.id);
  });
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
     renderMessengerRooms({ force: true });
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
     if (isHubBot(bot) && !peers().some(p => p && p.id === 'hubbot')) void toggleHubBotNotifyMute(qMute);
     else void togglePeerNotifyMute(bot, qMute, 'ktmStatus');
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
 // Track 3 side-chat tree: collapsible nested task rooms under this bot's 1:1 entry.
 const buildSideChatBranchForDirect = (directEntry, nestedTaskEntries) => {
  const botId = directEntry.bot ? text(directEntry.bot.id).trim() : '';
  if (!botId) return null;
  const children = nestedTaskEntries.filter(e => sideChatOwningBotId(e.cfg) === botId);
  if (!children.length) return null;
  const hasActiveChild = children.some(e => e.cfg.id === activeRoomId);
  const isOpen = hasActiveChild || sideChatOpenBranchBotIds.has(botId);
  const childWrapId = 'ktmSideChatChildren-' + botId.replace(/[^A-Za-z0-9._-]/g, '_');
  const branch = el('div', 'ktm-sidechat-branch' + (isOpen ? ' is-open' : ''));
  const actsRow = el('div', 'ktm-sidechat-acts');
  const toggle = el('button', 'ktm-sidechat-toggle');
  toggle.type = 'button';
  toggle.setAttribute('aria-expanded', String(isOpen));
  toggle.setAttribute('aria-controls', childWrapId);
  const unreadTotal = children.reduce((sum, e) => sum + Math.max(0, Number(e.unreadCnt) || 0), 0);
  const toggleLbl = t('사이드 채팅 ' + children.length + '건', children.length + ' side chats');
  toggle.setAttribute('aria-label', t(directEntry.cfg.name + ' 사이드 채팅 ' + children.length + '건 펼치기/접기', 'Toggle ' + children.length + ' side chats under ' + directEntry.cfg.name));
  toggle.append(el('span', 'ktm-sidechat-caret', isOpen ? '▾' : '▸'), el('span', '', toggleLbl));
  if (unreadTotal > 0) {
   const unreadDot = el('span', 'unread-dot', unreadTotal > 99 ? '99+' : String(unreadTotal));
   unreadDot.title = t('사이드 채팅 안 읽은 메시지 ' + unreadTotal + '건', unreadTotal + ' unread side-chat messages');
   unreadDot.setAttribute('aria-label', unreadDot.title);
   toggle.append(unreadDot);
  }
  toggle.addEventListener('click', () => {
   const nextOpen = !branch.classList.contains('is-open');
   branch.classList.toggle('is-open', nextOpen);
   toggle.setAttribute('aria-expanded', String(nextOpen));
   if (nextOpen) sideChatOpenBranchBotIds.add(botId);
   else sideChatOpenBranchBotIds.delete(botId);
  });
  actsRow.append(toggle);
  const addBtn = el('button', 'ktm-sidechat-add-btn', '+');
  addBtn.type = 'button';
  const addLbl = t(directEntry.cfg.name + '에 새 사이드 채팅(업무 주제방) 만들기', 'Create a new side chat (task topic room) with ' + directEntry.cfg.name);
  addBtn.setAttribute('aria-label', addLbl);
  addBtn.title = addLbl;
  addBtn.addEventListener('click', ev => {
   ev.stopPropagation();
   if (typeof openSplitTopicDialog === 'function') openSplitTopicDialog({ roomId: directEntry.cfg.id, triggerEl: addBtn });
  });
  actsRow.append(addBtn);
  branch.append(actsRow);
  const childWrap = el('div', 'ktm-sidechat-children');
  childWrap.id = childWrapId;
  for (const child of children) {
   const childRow = el('div', 'ktm-sidechat-child');
   renderRoomRow(child, childRow);
   childWrap.append(childRow);
  }
  branch.append(childWrap);
  return branch;
 };

 const entries = [];
 const pushEntry = rawEntry => {
  const triage = computeRoomTriageScore({
   pendingApprovals: rawEntry.pendingApprovals || 0,
   unansweredCount: rawEntry.unansweredCount || 0,
   unreadCount: rawEntry.unreadCnt || 0,
   activity: rawEntry.activityState || '',
   isOnline: rawEntry.filterOnline === true,
   isTaskReview: !!rawEntry.isTaskReview,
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
   avKind: '', avLabel: '', avColor: '', isOnline: true, filterOnline: true, unreadCnt: unreadForMe(roomRawMessages(hbCfg, roomIdx)).length, subtitle: hbSub,
   lastTime: last ? (localHourMinute(last.created_at) || relative(last.created_at)) : '',
   lastTs: last ? (Date.parse(last.created_at) || 0) : 0,
   activityState: working ? 'working' : '', typingList: hbTypingList, notifyMuted: hubBotNotifyMutedState(), bot: hbPeer,
   pendingApprovals: (pendingApprovalsByRoom.get(hbCfg.id) || 0) + (pendingApprovalsByRoom.get('hubbot') || 0), unansweredCount: 0, hasDraft: draftStore.has(HUBBOT_ROOM_ID),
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

 // 1) Complete conversation log (전체 대화기록)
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

 // 2a) Dedicated Task Topic Rooms (task:<id>)
 for (const tr of taskRoomSorted) {
  ensureRoomHistory(tr.id, {previewOnly: true});
  const cfg = roomConfig(tr.id), raw = roomRawMessages(cfg,roomIdx), tl = groupRoomTimeline(raw,cfg,roomIdx.map), last = tl[tl.length - 1];
  const unreadCnt = unreadForMe(raw).length;
  if (typeof ktmShouldHideGhostTaskRoom === 'function' && ktmShouldHideGhostTaskRoom(tr, { activeRoomId, unreadCnt, pendingApprovals: pendingApprovalsByRoom.get(tr.id) || 0, hasDraft: draftStore.has(tr.id), pinned: pinnedRoomSet.has(tr.id) })) continue;
  const trTyping = roomTypingPeers(cfg, raw);
  const isTaskReview = Boolean(cfg.isTaskRoom && cfg.task && String(cfg.task.status || '').trim().toLowerCase() === 'review');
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
   isTaskReview,
   haystack: (cfg.name + ' ' + cfg.members.map(id => displayName(id)).join(' ') + ' ' + taskSub).toLowerCase(),
  });
 }

 // 2b) Custom invited group rooms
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

 // 3) Direct 1:1 bot rooms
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
  if (ktmSidebarFilter === 'needs_you') return e.triage.needsAction;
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
 const needsActionEntries = sortRoomsByTriage(filteredEntries.filter(e => e.triage.needsAction && (!isGroupRoomArchived(e.id) || (e.pendingApprovals || 0) > 0)));
 if ((ktmSidebarFilter === 'all' || ktmSidebarFilter === 'needs_you') && needsActionEntries.length) {
  const needsApproveRooms = needsActionEntries.filter(e => (e.pendingApprovals || 0) > 0 || e.activityState === 'waiting').length;
  const needsReviewRooms = needsActionEntries.filter(e => e.isTaskReview).length;
  const needsBotReplyRooms = needsActionEntries.filter(e => (e.unansweredCount || 0) > 0).length;
  const needsPartsKo = [], needsPartsEn = [];
  if (needsApproveRooms > 0) { needsPartsKo.push('내 승인 ' + needsApproveRooms); needsPartsEn.push('Your approval ' + needsApproveRooms); }
  if (needsReviewRooms > 0) { needsPartsKo.push('검토 대기 ' + needsReviewRooms); needsPartsEn.push('In review ' + needsReviewRooms); }
  if (needsBotReplyRooms > 0) { needsPartsKo.push('봇 답장 대기 ' + needsBotReplyRooms); needsPartsEn.push('Awaiting bot ' + needsBotReplyRooms); }
  const needsSecEl = el('div', 'ktm-room-sec ktm-room-sec-triage');
  needsSecEl.append(el('span', 'ktm-room-sec-title', t('확인 필요 (' + needsActionEntries.length + ')', 'Needs You (' + needsActionEntries.length + ')')));
  if (needsPartsKo.length) needsSecEl.append(el('span', 'ktm-room-sec-sub', t(needsPartsKo.join(' · '), needsPartsEn.join(' · '))));
  list.append(needsSecEl);
  for (const e of needsActionEntries) {
   hoistedIds.add(e.id);
   renderRoomRow(e);
  }
 }

 if (ktmSidebarFilter === 'needs_you') return;

 // Section 2 — 안 읽음 (Unread): unread-only rooms right below 확인 필요.
 const renderUnreadSection = unreadEntries => {
  if (!unreadEntries.length) return;
  const unreadTotal = unreadEntries.reduce((sum, e) => sum + Math.max(0, Number(e.unreadCnt) || 0), 0);
  const unreadSecEl = el('div', 'ktm-room-sec ktm-room-sec-unread');
  unreadSecEl.append(el('span', 'ktm-room-sec-title', t('안 읽음 (' + unreadEntries.length + ')', 'Unread (' + unreadEntries.length + ')')));
  unreadSecEl.append(el('span', 'ktm-room-sec-sub', t('새 메시지 ' + unreadTotal + '건', unreadTotal + ' new')));
  list.append(unreadSecEl);
  for (const e of unreadEntries) {
   hoistedIds.add(e.id);
   renderRoomRow(e);
  }
 };
 if (ktmSidebarFilter === 'all') {
  const unreadEntries = sortRoomsByTriage(filteredEntries.filter(e => !hoistedIds.has(e.id) && e.triage.triageGroup === 'unread' && !isGroupRoomArchived(e.id)));
  renderUnreadSection(unreadEntries);
 }

 const hubPinnedItems = filteredEntries.filter(e => e.section === 'hub');
 if (hubPinnedItems.length) {
  list.append(el('div','ktm-room-sec ktm-room-sec-hubbot',t('내장 AI 비서','Built-in AI Assistant')));
  for (const e of hubPinnedItems) { hoistedIds.add(e.id); renderRoomRow(e); }
 }
 if (ktmSidebarFilter === 'unread') {
  renderUnreadSection(sortRoomsByTriage(filteredEntries.filter(e => !isGroupRoomArchived(e.id) && !hoistedIds.has(e.id))));
  syncKtmMobileMoreRoomsBtn();
  return;
 }
 if (ktmSidebarFilter === 'online') {
  for (const e of sortRoomsByTriage(filteredEntries.filter(e => !isGroupRoomArchived(e.id)))) renderRoomRow(e);
  syncKtmMobileMoreRoomsBtn();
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
 const taskItems = showHiddenRooms
  ? taskItemsAll.map(e => isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task) ? { ...e, sidebarMuted: true } : e)
  : taskItemsAll.filter(e => !isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task));
 const sideChatNestedTaskRoomIds = new Set();
 const sideChatNestedTaskEntries = [];
 const standaloneTaskItems = taskItems;
 const visibleCompletedTaskRooms = taskItems.filter(e => isTaskRoomHiddenCandidate(e.cfg.id, e.cfg.task));
 const hiddenCompletedTaskRooms = taskItemsAll.filter(e => isTaskRoomHiddenInSidebar(e.cfg.id, e.cfg.task));
 const totalCompletedTaskRooms = visibleCompletedTaskRooms.length + hiddenCompletedTaskRooms.length;
 if (taskItems.length || hiddenCompletedTaskRooms.length) {
  const taskSec = el('div','ktm-room-sec ktm-room-sec-task');
  taskSec.append(el('span','ktm-room-sec-title',t('📋 업무 주제방','📋 Task Topic Rooms')));
  const taskSecActs = el('div','ktm-task-room-sec-acts');
  const autoHideBtn = el('button', 'ktm-task-room-chip', totalCompletedTaskRooms > 0 ? t('완료 자동숨김 (' + totalCompletedTaskRooms + ')', 'Auto-hide done (' + totalCompletedTaskRooms + ')') : t('완료 자동숨김', 'Auto-hide done'));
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
   if (nextAuto) {
    saveHiddenTaskRoomPrefs({ auto_hide_completed: true });
   } else {
    const completedIds = new Set(taskItemsAll.filter(e => isTaskRoomHiddenCandidate(e.cfg.id, e.cfg.task)).map(e => e.cfg.id));
    const remainingHiddenIds = hiddenTaskRoomPrefs.hidden_room_ids.filter(id => !completedIds.has(id));
    saveHiddenTaskRoomPrefs({ auto_hide_completed: false, hidden_room_ids: remainingHiddenIds });
   }
   renderMessengerRooms({ force: true });
   showToast(nextAuto ? t('완료 업무방 자동숨김을 켰습니다.', 'Enabled auto-hide for completed task rooms.') : t('완료 업무방 자동숨김을 껐습니다.', 'Disabled auto-hide for completed task rooms.'), 'success');
  });
  taskSecActs.append(autoHideBtn);
  if (taskSecActs.childNodes.length) taskSec.append(taskSecActs);
  list.append(taskSec);
  for (const e of standaloneTaskItems) renderRoomRow(e);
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
    renderMessengerRooms({ force: true });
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
   for (const e of directItems) {
    renderRoomRow(e);
    if (!isMobileViewport() && sideChatNestedTaskEntries.length && e.bot && e.cfg.type === 'direct') {
     const branch = buildSideChatBranchForDirect(e, sideChatNestedTaskEntries);
     if (branch) list.append(branch);
    }
   }
  }
 }
 const peerItems = bySection('peer');
 if (peerItems.length) {
  list.append(el('div','ktm-room-sec',t('🤖 봇끼리 대화','🤖 Bot-to-Bot')));
  for (const e of peerItems) renderRoomRow(e);
 }
 // Preserve the user's scroll position across the rebuild: restore immediately,
 // then once more next frame (layout may settle) unless the user is scrolling now.
 list.scrollTop = prevScrollTop;
 list.scrollLeft = prevScrollLeft;
 ktmRoomListDeferredRender = false;
 if (Date.now() >= ktmRoomListInteractingUntil) {
  requestAnimationFrame(() => {
   if (Date.now() >= ktmRoomListInteractingUntil) {
    list.scrollTop = prevScrollTop;
    list.scrollLeft = prevScrollLeft;
   }
  });
 }
 // Only user-forced renders (room selection, filter clicks) scroll the active item
 // into view; periodic refreshes must never move the list under the user.
 if (opts && opts.force) {
  const activeItem = $('ktmRoomList') && $('ktmRoomList').querySelector('.ktm-room-item.active');
  if (activeItem && typeof activeItem.scrollIntoView === 'function') activeItem.scrollIntoView({block:'nearest',inline:'nearest'});
 }
 syncKtmMobileMoreRoomsBtn();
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
// HubBot is a virtual peer (never in peers()), so its room alert bell rides a
// local store plus PATCH /api/peers/hubbot instead of the generic peer PATCH path.
function hubBotNotifyMutedState() {
 const realPeer = peers().find(p => p && p.id === 'hubbot');
 if (realPeer) return isNotifyMuted(realPeer);
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 if (hb && typeof hb.notify_muted === 'boolean') return Boolean(hb.notify_muted);
 try { return localStorage.getItem('peers_bridge.ktmHubBotNotifyMuted') === '1'; } catch (e) { return false; }
}
async function toggleHubBotNotifyMute(buttonEl) {
 const nextMuted = !hubBotNotifyMutedState();
 try { localStorage.setItem('peers_bridge.ktmHubBotNotifyMuted', nextMuted ? '1' : '0'); } catch (e) {}
 if (buttonEl) buttonEl.disabled = true;
 renderMessengerRooms({ force: true });
 renderMessengerIfOpen();
 try {
  await api('/api/peers/hubbot', { method: 'PATCH', body: JSON.stringify({ notify_muted: nextMuted }) });
  showToast(nextMuted ? t('허브봇 봇 알림을 껐습니다', 'Muted alerts for HubBot') : t('허브봇 봇 알림을 켰습니다', 'Enabled alerts for HubBot'), 'success');
 } catch (error) {
  showToast(error && error.message ? error.message : String(error), 'warn');
 } finally {
  if (buttonEl) buttonEl.disabled = false;
  renderMessengerRooms({ force: true });
  renderMessengerIfOpen();
 }
}
// Cold-start hydration: the hub snapshot's hubbot object carries no mute flag,
// so once peers are live we read the broker's top-level virtual peer view
// (GET /api/peers -> hubbot_peer.notify_muted) and seed the local store. The
// stronger sources above (real hubbot peer row, snapshot flag) always win.
let hubBotNotifyMutedHydrationDone = false;
async function hydrateHubBotNotifyMutedFromBroker() {
 if (hubBotNotifyMutedHydrationDone || !peers().length) return;
 hubBotNotifyMutedHydrationDone = true;
 try {
  const data = await api('/api/peers');
  const virtual = data && typeof data === 'object' ? data.hubbot_peer : null;
  if (!virtual || typeof virtual !== 'object' || typeof virtual.notify_muted !== 'boolean') return;
  if (peers().some(p => p && p.id === 'hubbot')) return;
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  if (hb && typeof hb.notify_muted === 'boolean') return;
  const next = virtual.notify_muted ? '1' : '0';
  let current = '0';
  try { current = localStorage.getItem('peers_bridge.ktmHubBotNotifyMuted') === '1' ? '1' : '0'; } catch (e) {}
  if (next === current) return;
  try { localStorage.setItem('peers_bridge.ktmHubBotNotifyMuted', next); } catch (e) { return; }
  renderMessengerRooms({ force: true });
  renderMessengerIfOpen();
 } catch (e) { /* best-effort hydration; the local seed stays untouched */ }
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
   const notifyMuted = isHubBot(directPeer) ? hubBotNotifyMutedState() : isNotifyMuted(directPeer);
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
   const livekitReady = !!(voiceServerCfg && voiceServerCfg.livekit_enabled);
   ktmCallBtn.disabled = !livekitReady;
   if (livekitReady) {
    ktmCallBtn.setAttribute('aria-disabled', 'false');
    const callTitle = t(
     peerLabel(directPeer) + ' 봇과 실시간 음성 통화' + (directPeer.effective_voice_label ? ' · ' + directPeer.effective_voice_label : ''),
     'Start voice call with ' + peerLabel(directPeer) + (directPeer.effective_voice_label ? ' · ' + directPeer.effective_voice_label : '')
    );
    ktmCallBtn.setAttribute('aria-label', callTitle);
    ktmCallBtn.title = callTitle;
   } else {
    const gateTitle = t(
     'LiveKit 미설정 (음성 설정에서 LiveKit을 연결하면 통화가 활성화됩니다)',
     'LiveKit not configured (connect LiveKit in Voice Settings to enable calls)'
    );
    ktmCallBtn.setAttribute('aria-disabled', 'true');
    ktmCallBtn.setAttribute('aria-label', gateTitle);
    ktmCallBtn.title = gateTitle;
   }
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
 // Track M2: the HubBot room keeps its alert bell like any bot direct room.
 if (readHubBotRoom && ktmNotifyBtn) ktmNotifyBtn.hidden = !(cfg.type === 'direct' && directPeer && !isHuman(directPeer));
 ktmApplyToolbarVisibility();
 const toolbarEditPop = $('ktmToolbarEditPopover');
 if (toolbarEditPop && !toolbarEditPop.hidden) renderKtmToolbarEditList();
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
  const showOffSvc = !!(isDirectWebSvc && !online(directPeer) && !(directPeer.service_config && directPeer.service_config.cloud_connected));
  offBanner.hidden = !showOffSvc;
  if (showOffSvc) {
   $('ktmOfflineSvcText').textContent = t('이 봇은 아직 연결 설정이 완료되지 않았습니다', 'This bot is not connected yet');
   setKubBtnLabel('ktmOfflineSvcGuide', t('설정 마법사 열기', 'Open Setup Wizard'));
  }
 }
}
/* DOM-safe SVG icon renderer for the TTS voice-play buttons (CEO: sleek line-art
   replacing the clunky 🔊/⏳/⏹ emoji). Builds nodes only through the global
   svg() createElementNS helper — zero HTML-string sinks.
   mode: 'idle' (speaker + sound wave) | 'loading' (3-dot) | 'playing' (stop square) */
function setSpeakBtnIcon(btn, mode) {
 if (!btn) return;
 const parts = mode === 'loading'
  ? [
   ['circle', { cx: 4, cy: 8, r: 1.4, fill: 'currentColor' }],
   ['circle', { cx: 8, cy: 8, r: 1.4, fill: 'currentColor' }],
   ['circle', { cx: 12, cy: 8, r: 1.4, fill: 'currentColor' }],
  ]
  : mode === 'playing'
  ? [['rect', { x: 4.6, y: 4.6, width: 6.8, height: 6.8, rx: 1.2 }]]
  : [
   ['path', { d: 'M2.2 6.1v3.8h2.1l3.4 2.9V3.2L4.3 6.1H2.2z' }],
   ['path', { d: 'M10.1 6.2a2.6 2.6 0 0 1 0 3.6' }],
   ['path', { d: 'M11.9 4.4a5.1 5.1 0 0 1 0 7.2' }],
  ];
 const root = svg('svg', { class: 'kt-tts-ico', viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' });
 root.setAttribute('width', '15');
 root.setAttribute('height', '15');
 for (const [tag, attrs] of parts) {
  const node = svg(tag, attrs);
  if (attrs.fill != null) {
   node.setAttribute('fill', 'currentColor');
   node.setAttribute('stroke', 'none');
  } else {
   node.setAttribute('fill', 'none');
   node.setAttribute('stroke', 'currentColor');
   node.setAttribute('stroke-width', '1.4');
   node.setAttribute('stroke-linecap', 'round');
   node.setAttribute('stroke-linejoin', 'round');
  }
  root.append(node);
 }
 btn.replaceChildren(root);
}

/* --- Inline participant chips: 1 representative + click-to-list popover (CEO: no 2nd line) ---
   The old per-member chip list wrapped onto a second header line; now only ONE
   representative participant button renders inside .ktm-title-row, followed by
   the task status pill. Clicking it opens #ktmMembersPopover with the full list. */
function syncKtmChipsVisibility() {
 const chipsEl = $('ktmChips');
 if (chipsEl) chipsEl.hidden = chipsEl.childElementCount === 0;
}
function ktmMemberInfo(id) {
 const peer = peers().find(p => p.id === id);
 const muted = isMuted(peer), act = peer ? peerActivity(peer) : {state:'idle'}, isLive = peer ? online(peer) : false, isDeg = peerDegraded(peer);
 const dot = (isDeg || muted || act.state === 'waiting') ? 'var(--amber)' : (act.state === 'working' ? 'var(--cyan)' : (isLive ? 'var(--live-dot)' : 'var(--dead-dot)'));
 const status = isDeg ? t('API 끊김', 'API Degraded') : muted ? t('⏸ 일시정지', '⏸ Paused') : act.state === 'working' ? t('작업중', 'Working') : act.state === 'waiting' ? t('승인대기', 'Waiting') : (isLive ? t('온라인', 'Online') : t('오프라인', 'Offline'));
 const name = displayName(id);
 const isBot = !!(peer && !isHuman(peer));
 return { id, name, dot, status, isBot, title: isDeg ? (peerBackendError(peer) || t('로컬 봇 API 연결이 끊겼습니다', 'Local bot API is unreachable')) : '' };
}
function renderKtmMemberChips(chips, cfg) {
 const parts = (cfg.members || []).map(m => ktmMemberInfo(m));
 if (!parts.length) return;
 const rep = parts[0];
 const btn = el('button', 'ktm-member-rep-btn');
 btn.type = 'button';
 btn.setAttribute('aria-expanded', 'false');
 btn.setAttribute('aria-controls', 'ktmMembersPopover');
 const dot = el('i');
 dot.style.background = rep.dot;
 btn.append(dot, document.createTextNode(rep.name + (parts.length > 1 ? ' +' + (parts.length - 1) : '')));
 const repLabel = t('참여자 목록 보기 (총 ' + parts.length + '명)', 'View participant list (' + parts.length + ' total)');
 btn.setAttribute('aria-label', repLabel);
 btn.title = repLabel;
 btn.addEventListener('click', ev => { ev.stopPropagation(); toggleKtmMembersPopover(); });
 chips.append(btn);
}
function closeKtmMembersPopover(restoreFocus = false) {
 const pop = $('ktmMembersPopover'), repBtn = document.querySelector('.ktm-member-rep-btn');
 if (pop) pop.hidden = true;
 if (repBtn) {
  repBtn.setAttribute('aria-expanded', 'false');
  if (restoreFocus) repBtn.focus();
 }
}
function renderKtmMembersPopover() {
 const body = $('ktmMembersPopList');
 if (!body) return;
 body.replaceChildren();
 const cfg = roomConfig(activeRoomId);
 const parts = (cfg.members || []).map(m => ktmMemberInfo(m));
 if (!parts.length) {
  body.append(el('p', 'empty', t('참여자가 없습니다.', 'No participants.')));
  return;
 }
 for (const m of parts) {
  const row = el('button', 'ktm-member-row');
  row.type = 'button';
  const dot = el('i');
  dot.style.background = m.dot;
  row.append(dot, el('span', 'ktm-member-name', m.name), el('span', 'ktm-member-status', m.status));
  const rowTitle = m.name + ' · ' + m.status + (m.title ? ' · ' + m.title : '');
  row.setAttribute('aria-label', rowTitle);
  row.title = rowTitle;
  row.addEventListener('click', () => {
   closeKtmMembersPopover(false);
   const peer = peers().find(p => p.id === m.id);
   if (!peer || isHuman(peer)) return;
   if (isHost(peer)) { const repChild = hostChildren(peer.id)[0]; openMessengerRoom(repChild ? 'direct:' + repChild.id : HUBBOT_ROOM_ID); return; }
   openMessengerRoom('direct:' + m.id);
  });
  body.append(row);
 }
}
function toggleKtmMembersPopover() {
 const pop = $('ktmMembersPopover'), repBtn = document.querySelector('.ktm-member-rep-btn');
 if (!pop) return;
 if (!pop.hidden) { closeKtmMembersPopover(false); return; }
 renderKtmMembersPopover();
 pop.hidden = false;
 if (repBtn) repBtn.setAttribute('aria-expanded', 'true');
}
function filterVisibleOptimisticEntries(optimisticList, timeline, nowMs = Date.now()) {
 const rows = Array.isArray(optimisticList) ? optimisticList : [];
 const items = Array.isArray(timeline) ? timeline : [];
 if (!rows.length) return [];
 const now = Number.isFinite(nowMs) ? nowMs : Date.now();
 return rows.filter(opt => {
  if (!opt || opt.status === 'failed') return true;
  const optText = text(opt.text).trim();
  if (!optText) return true;
  const parsedOptStamp = Date.parse(opt.createdAt || '');
  const optStamp = Number.isFinite(parsedOptStamp) ? parsedOptStamp : now;
  return !items.some(item => {
   if (!item) return false;
   const outgoing = item.fromMe === true || (typeof isMeSender === 'function' && isMeSender(item.fromId));
   if (!outgoing || text(item.text).trim() !== optText) return false;
   let stamp = Number(item.stamp);
   if (!Number.isFinite(stamp) || stamp <= 0) stamp = Date.parse(item.sent_at || '');
   if (!Number.isFinite(stamp) || stamp <= 0) return false;
   return Math.abs(stamp - optStamp) <= 60000;
  });
 });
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
 else renderKtmMemberChips(chips, cfg);
 syncKtmChipsVisibility();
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
 renderHubBotNeedsYouBar();
 if (hbRoom) void loadHubBotBriefing();
 const timeline = groupRoomTimeline(raw,cfg,roomIdx.map);
 const threadIndex = buildReplyThreadsIndex(timeline);
 lastRenderedRoomTimeline = timeline;
 lastRenderedRoomThreadIndex = threadIndex;
 lastRenderedRoomCfg = cfg;
 const isAutoReadBaselineInit = ensureAutoReadBaseline(cfg, timeline);
 const typingPeers = isHistory ? [] : roomTypingPeers(cfg, raw);
 const pendingOptimistic = isHistory ? [] : filterVisibleOptimisticEntries(optimisticListForRoom(optimisticMessages, cfg.id), timeline);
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
  !timeline.length && !typingPeers.length && !pendingOptimistic.length ? 'empty' : 'has',
  typeof roomUnreadDividerId !== 'undefined' ? text(roomUnreadDividerId[cfg.id]) : '',
  typeof ktmRoomSearchState !== 'undefined' && ktmRoomSearchState.open ? (text(ktmRoomSearchState.query) + ':' + text(ktmRoomSearchState.index)) : '',
  typeof optimisticSigForRoom === 'function' ? optimisticSigForRoom({[cfg.id]: pendingOptimistic}, cfg.id) : '',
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
 if (!preserveScroll && hasSelectionInside(log) && (!scrollToBottom || (typeof isApprovalFormFocused === 'function' && isApprovalFormFocused(log) && log.dataset.renderSig?.split('|')[0] === String(cfg.id)))) { deferredSelectionRenders.add('messenger'); return; }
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
   const goHubBtn = el('button', 'empty-state-cta primary', t('🤖 허브봇 대화 열기', '🤖 Open HubBot Chat'));
   goHubBtn.type = 'button';
   goHubBtn.addEventListener('click', () => selectMessengerRoom(HUBBOT_ROOM_ID));
   emptyActs.append(goHubBtn);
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
   const senderPeer = !item.fromMe ? peerOrHubBotById(item.fromId) : null;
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
    const quickSpeakBtn = el('button','kt-tts-quick kt-speak-btn');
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
    const speakBtn = el('button','kt-act-btn kt-speak-btn');
    speakBtn.type = 'button';
    speakBtn.dataset.ttsKey = ttsKey;
    applyTtsBtnState(speakBtn, activeTtsKey === ttsKey ? activeTtsState : 'idle');
    speakBtn.addEventListener('click',event => { event.stopPropagation(); speakMessageText(item.text, speakBtn, ttsKey, { peerId: (!item.fromMe && item.fromId) ? item.fromId : '' }); });
    acts.append(speakBtn);
   }
   if (item.id != null && text(item.text).trim()) {
    const pinBtn = el('button','kt-act-btn','📌');
    pinBtn.type = 'button';
    wireKtmPinTaskButton(pinBtn, item, cfg);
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
   if (!item.fromMe && item.raw && item.raw.trace && typeof buildKtTraceSummaryBar === 'function') {
    const traceBarWrap = buildKtTraceSummaryBar(item, cfg);
    if (traceBarWrap) col.append(traceBarWrap);
   }
   wrap.append(bubble,meta,acts);
   col.append(wrap);
   if (unansRow) col.append(unansRow);
   if (item.id != null && typeof QUICK_REACTIONS !== 'undefined' && typeof msgReactionsStore !== 'undefined' && msgReactionsStore) {
    const activeReacts = msgReactionsStore.get(item.id);
    // Default (un-reacted) quick-reaction emoji row is hidden via CSS so bubbles stay clean.
    const reactRow = el('div', 'kt-react-row' + (activeReacts.length ? ' has-active-reactions' : ''));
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
   const optRow = el('div', 'kt-row right first kt-opt-row ' + (isFailed ? 'failed' : 'pending'));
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
 const didUnreadJump = typeof maybeScrollToUnreadDividerOnOpen === 'function' && maybeScrollToUnreadDividerOnOpen(cfg, log, scrollToBottom, didAutoJump);
 if (!didAutoJump && !didUnreadJump) {
  if (preserveScroll) log.scrollTop = Math.max(0, prevScrollTop + (log.scrollHeight - prevScrollHeight));
  else if (wasNearBottom) log.scrollTop = log.scrollHeight;
 }
 const latestItemId = timeline.length ? Number(timeline[timeline.length - 1].id || 0) : 0;
 syncKtmScrollBottomState(cfg.id, latestItemId, !didAutoJump && !didUnreadJump && (scrollToBottom || wasNearBottom));
 handleAutoReadNewMessages(cfg, timeline, log, { skipSpeak: isAutoReadBaselineInit || preserveScroll });
 if (typeof renderThreadDrawerIfOpen === 'function') renderThreadDrawerIfOpen();
 if (typeof renderGalleryDrawerIfOpen === 'function') renderGalleryDrawerIfOpen();
 if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
 if (typeof renderKtmBotPanelIfOpen === 'function') renderKtmBotPanelIfOpen();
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
 if (typeof savePreference === 'function') savePreference('peers_bridge.lastView','messenger');
 if (dlg.open && activeRoomId && nextRoom && activeRoomId !== nextRoom && activeRoomId !== 'all') {
  markActiveRoomReadOnLeave(activeRoomId);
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
 renderMessengerRooms({ force: true });
 renderMessengerMain(true);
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
 for (const bot of assignableBotsWithHubBot()) {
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
$('openMessenger').addEventListener('click',() => {
 const preferredRoom = firstUnreadRoomId() || (activeRoomId !== 'all' ? activeRoomId : '');
 openMessengerRoom(preferredRoom && preferredRoom !== 'all' ? preferredRoom : HUBBOT_ROOM_ID);
});
$('openDirectChat').addEventListener('click',() => {
 const peer = peers().find(p => p.id === selected); if (!peer) return;
 if (isHuman(peer)) openMessengerRoom(HUBBOT_ROOM_ID);
 else if (isHost(peer)) { const rep = hostChildren(peer.id)[0]; openMessengerRoom(rep ? 'direct:' + rep.id : HUBBOT_ROOM_ID); }
 else openMessengerRoom('direct:' + peer.id);
});
$('ktmClose').addEventListener('click',() => { cancelInlineRename(); $('messengerDialog').close(); });
$('ktmStopBtn').addEventListener('click',() => { void interruptWorkingBotsInActiveRoom(); });
$('ktmWorkToggle').addEventListener('click',() => { ktmWorkExpanded = !ktmWorkExpanded; renderMessengerWorkBar(roomConfig(activeRoomId)); });
$('ktmGoAll').addEventListener('click',() => selectMessengerRoom(HUBBOT_ROOM_ID));
$('ktmRenameBtn').addEventListener('click',openInlineRename);
$('ktmRoomTitle').addEventListener('click',() => { if (roomConfig(activeRoomId).type === 'group') openInlineRename(); });
$('ktmRenameForm').addEventListener('submit',event => { event.preventDefault(); commitInlineRename(); });
$('ktmRenameCancel').addEventListener('click',cancelInlineRename);
$('ktmRenameInput').addEventListener('keydown',event => {
 if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); cancelInlineRename(); }
});
$('messengerDialog').addEventListener('click',event => { if (Date.now() < suppressDialogBackdropUntil) return; if (event.target === $('messengerDialog')) $('messengerDialog').close(); });
$('messengerDialog').addEventListener('cancel', event => {
 if ($('ktmToolbarEditPopover') && !$('ktmToolbarEditPopover').hidden) {
  event.preventDefault();
  closeKtmToolbarEditPopover(true);
  return;
 }
 if ($('ktmMembersPopover') && !$('ktmMembersPopover').hidden) {
  event.preventDefault();
  closeKtmMembersPopover(true);
  return;
 }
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
  return;
 }
 if ($('ktmBotPanel') && !$('ktmBotPanel').hidden) {
  event.preventDefault();
  if (typeof closeKtmBotPanel === 'function') closeKtmBotPanel(true);
 }
});
$('messengerDialog').addEventListener('close',() => {
 if (typeof savePreference === 'function') savePreference('peers_bridge.lastView','topology');
 if (ktmDraftRoomId && ktmDraftRoomId !== 'history' && $('ktmInput')) {
  draftStore.set(ktmDraftRoomId, $('ktmInput').value);
 }
 markActiveRoomReadOnLeave(activeRoomId);
 ktmDraftRoomId = '';
 if ($('ktmToast')) { $('ktmToast').hidden = true; $('ktmToast').replaceChildren(); }
 if (typeof closeKtmRoomSearch === 'function') closeKtmRoomSearch(false);
 if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(false);
 closeKtmToolbarEditPopover(false);
 closeKtmMembersPopover(false);
 if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(false);
 if (typeof closeThreadDrawer === 'function') closeThreadDrawer(false);
 if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(false);
 if (typeof closeSlashMenu === 'function') closeSlashMenu();
 if (typeof closeKtmBotPanel === 'function') closeKtmBotPanel(false);
 resetAutoReadBaseline();
 if (voiceCallState.active) void endVoiceCall({ silent: true });
});
// --- Mobile Web Room List: HubBot+pinned top strip, "더보기" vertical list, 숨김 ON/OFF ---
// Collapsed (default <= 760px): #ktmRoomList shows only HubBot + pinned rooms as the
// horizontal top strip. Expanded (.is-mobile-rooms-open): full vertical scrollable list.
let ktmMobileRoomsOpen = false;
function ktmMobileSidebarEl() {
 return document.querySelector('.ktm-sidebar');
}
function ktmMobileExtraRoomsCount() {
 const list = $('ktmRoomList');
 return list ? list.querySelectorAll('[data-mobile-pinned="false"]').length : 0;
}
function syncKtmMobileMoreRoomsBtn() {
 const btn = $('ktmMobileMoreRoomsBtn');
 if (!btn) return;
 btn.setAttribute('aria-expanded', String(ktmMobileRoomsOpen));
 const cnt = ktmMobileExtraRoomsCount();
 btn.textContent = ktmMobileRoomsOpen
  ? t('접기', 'Collapse')
  : t('더보기 (' + cnt + ')', 'More (' + cnt + ')');
}
function setKtmMobileRoomsOpen(open) {
 ktmMobileRoomsOpen = open;
 const sidebar = ktmMobileSidebarEl();
 if (sidebar) sidebar.classList.toggle('is-mobile-rooms-open', open);
 syncKtmMobileMoreRoomsBtn();
}
if ($('ktmMobileMoreRoomsBtn')) {
 $('ktmMobileMoreRoomsBtn').addEventListener('click', () => setKtmMobileRoomsOpen(!ktmMobileRoomsOpen));
}
function syncKtmHiddenToggleBtn() {
 const btn = $('ktmHiddenToggleBtn');
 if (!btn) return;
 btn.setAttribute('aria-pressed', String(showHiddenRooms));
 btn.textContent = showHiddenRooms ? t('숨김 ON', 'Hidden ON') : t('숨김 OFF', 'Hidden OFF');
}
if ($('ktmHiddenToggleBtn')) {
 syncKtmHiddenToggleBtn();
 $('ktmHiddenToggleBtn').addEventListener('click', () => {
  showHiddenRooms = !showHiddenRooms;
  try { localStorage.setItem('peers_bridge.showHiddenRooms', showHiddenRooms ? '1' : '0'); } catch {}
  syncKtmHiddenToggleBtn();
  renderMessengerRooms({ force: true });
  showToast(
   showHiddenRooms
    ? t('숨긴 대화방을 목록에 표시합니다.', 'Hidden rooms are now shown in the list.')
    : t('숨긴 대화방을 목록에서 숨겼습니다.', 'Hidden rooms are now hidden from the list.'),
   'success'
  );
 });
}

/* --- Chat toolbar customizer (도구 편집): scrollbar-free tailored .ktm-head-acts --- */
/* Catalog of toggleable toolbar tools. Contextual room actions (ktmNextUnreadBtn,
   ktmTaskBoardBtn, ktmHideTaskRoomBtn, ktmArchiveGroupRoomBtn, ktmConfirmTaskDoneBtn,
   ktmScopeWrap, ktmHubBotSettingsBtn, ktmToolbarEditBtn) are intentionally NOT listed
   so room-specific actions always stay visible. */
const KTM_TOOLBAR_ITEMS = [
 { id: 'ktmAutoReadBtn', labelKo: '자동읽기', labelEn: 'Auto-read', icon: 'eye', defaultVisible: false },
 { id: 'ktmNotifyBtn', labelKo: '알림', labelEn: 'Notifications', icon: 'bell', defaultVisible: true },
 { id: 'ktmCallBtn', labelKo: '통화', labelEn: 'Call', icon: 'phone', defaultVisible: true },
 { id: 'ktmBotPanelBtn', labelKo: '봇 작업 패널', labelEn: 'Bot Panel', icon: 'panel', defaultVisible: true },
 { id: 'ktmRoomSearchToggle', labelKo: '대화방 내 검색', labelEn: 'Room Search', icon: 'search', defaultVisible: true },
 { id: 'ktmGoalToolbarBtn', labelKo: '목표 설정', labelEn: 'Goal', icon: 'target', defaultVisible: false },
 { id: 'ktmMuteBtn', labelKo: '일시정지', labelEn: 'Pause', icon: 'pause', defaultVisible: false },
 { id: 'ktmSummarizeBtn', labelKo: '의견 정리', labelEn: 'Summarize', icon: 'doc', defaultVisible: false },
 { id: 'ktmInviteBtn', labelKo: '멤버 편집', labelEn: 'Edit Members', icon: 'users', defaultVisible: false },
 { id: 'ktmSplitTopicBtn', labelKo: '주제 분리', labelEn: 'Split Topic', icon: 'swap', defaultVisible: false },
 { id: 'ktmDeleteRoomBtn', labelKo: '방 삭제', labelEn: 'Delete Room', icon: 'trash', defaultVisible: false },
 { id: 'ktmReactionFilterBtn', labelKo: '반응 필터', labelEn: 'Reaction Filter', icon: 'filter', defaultVisible: false },
 { id: 'ktmBookmarksBtn', labelKo: '저장된 메시지', labelEn: 'Saved Messages', icon: 'star', defaultVisible: false },
 { id: 'ktmGalleryBtn', labelKo: '미디어·파일', labelEn: 'Media·Files', icon: 'link', defaultVisible: false },
 { id: 'ktmSplitBtn', labelKo: '분할 화면', labelEn: 'Split View', icon: 'swap', defaultVisible: false },
 { id: 'ktmDensityBtn', labelKo: '채팅 밀도', labelEn: 'Density', icon: 'list', defaultVisible: false },
 { id: 'ktmSoundBtn', labelKo: '알림음', labelEn: 'Sound', icon: 'speaker', defaultVisible: false },
 { id: 'chatQuickToolsBellBtn', labelKo: '빠른 도구', labelEn: 'Quick Tools', icon: 'bolt', defaultVisible: false },
 { id: 'ktmVoiceReviewBtn', labelKo: '음성 제안', labelEn: 'Voice Review', icon: 'mic', defaultVisible: false },
];
const KTM_VISIBLE_TOOLS_KEY = 'peers_bridge.ktmVisibleTools';
function ktmDefaultVisibleTools() {
 const out = {};
 for (const it of KTM_TOOLBAR_ITEMS) out[it.id] = it.defaultVisible;
 return out;
}
function ktmLoadVisibleTools() {
 const out = ktmDefaultVisibleTools();
 try {
  const raw = JSON.parse(localStorage.getItem(KTM_VISIBLE_TOOLS_KEY) || 'null');
  if (raw && typeof raw === 'object') {
   for (const it of KTM_TOOLBAR_ITEMS) if (typeof raw[it.id] === 'boolean') out[it.id] = raw[it.id];
  }
 } catch {}
 return out;
}
let ktmVisibleTools = ktmLoadVisibleTools();
function ktmSaveVisibleTools() {
 try { localStorage.setItem(KTM_VISIBLE_TOOLS_KEY, JSON.stringify(ktmVisibleTools)); } catch {}
}
function ktmApplyToolbarVisibility() {
 let hiddenCnt = 0;
 for (const it of KTM_TOOLBAR_ITEMS) {
  const btn = $(it.id);
  if (!btn) continue;
  if (ktmVisibleTools[it.id] === false) { btn.setAttribute('data-tool-hidden', 'true'); if (!btn.hidden) hiddenCnt++; }
  else btn.removeAttribute('data-tool-hidden');
 }
 const eBtn = $('ktmToolbarEditBtn');
 if (eBtn) { eBtn.title = t('도구 편집 (숨겨진 도구 ' + hiddenCnt + '개)', 'Edit tools (' + hiddenCnt + ' hidden)'); eBtn.setAttribute('aria-label', eBtn.title); }
}
function renderKtmToolbarEditList() {
 const list = $('ktmToolbarEditList');
 if (!list) return;
 list.replaceChildren();
 for (const it of KTM_TOOLBAR_ITEMS) {
  const btn = $(it.id);
  if (!btn || btn.hidden) continue;
  const row = el('label', 'ktm-toolbar-edit-row');
  const cb = el('input');
  cb.type = 'checkbox';
  cb.checked = ktmVisibleTools[it.id] !== false;
  cb.setAttribute('aria-label', t(it.labelKo + ' 표시', 'Show ' + it.labelEn));
  cb.addEventListener('change', () => {
   ktmVisibleTools[it.id] = cb.checked;
   ktmSaveVisibleTools();
   ktmApplyToolbarVisibility();
   if (cb.checked && typeof btn.scrollIntoView === 'function') btn.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });
  });
  const name = el('span', 'ktm-toolbar-edit-name', t(it.labelKo, it.labelEn));
  const nameEn = el('span', 'ktm-toolbar-edit-name-en', it.labelEn);
  const srcSvg = btn.querySelector('svg.ktm-ico:not([hidden])') || btn.querySelector('svg.ktm-ico');
  const ico = srcSvg ? srcSvg.cloneNode(true) : createKubaiIcon(it.icon, { size: 'sm' });
  row.append(cb, ico, name, nameEn);
  list.append(row);
 }
}
function closeKtmToolbarEditPopover(restoreFocus = false) {
 const pop = $('ktmToolbarEditPopover'), btn = $('ktmToolbarEditBtn');
 if (pop) pop.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus) btn.focus();
 }
}
function toggleKtmToolbarEditPopover() {
 const pop = $('ktmToolbarEditPopover'), btn = $('ktmToolbarEditBtn');
 if (!pop) return;
 if (!pop.hidden) { closeKtmToolbarEditPopover(false); return; }
 renderKtmToolbarEditList();
 pop.hidden = false;
 if (btn) btn.setAttribute('aria-expanded', 'true');
}
if ($('ktmToolbarEditBtn')) {
 $('ktmToolbarEditBtn').addEventListener('click', () => toggleKtmToolbarEditPopover());
}
if ($('ktmToolbarEditClose')) {
 $('ktmToolbarEditClose').addEventListener('click', () => closeKtmToolbarEditPopover(true));
}
if ($('ktmToolbarEditReset')) {
 $('ktmToolbarEditReset').addEventListener('click', () => {
  ktmVisibleTools = ktmDefaultVisibleTools();
  ktmSaveVisibleTools();
  ktmApplyToolbarVisibility();
  renderKtmToolbarEditList();
 });
}
if ($('ktmMembersPopClose')) {
 $('ktmMembersPopClose').addEventListener('click', () => closeKtmMembersPopover(true));
}
// Outside-click dismissal for both header popovers (clicks inside them or on their
// trigger buttons keep them open).
$('messengerDialog').addEventListener('click', event => {
 const target = event.target;
 const inside = (id, btnId) => {
  if (target.closest && typeof target.closest === 'function') {
   if (target.closest('#' + id) || target.closest('#' + btnId)) return true;
  }
  return target === $(id) || target === $(btnId);
 };
 if ($('ktmToolbarEditPopover') && !$('ktmToolbarEditPopover').hidden && !inside('ktmToolbarEditPopover', 'ktmToolbarEditBtn')) closeKtmToolbarEditPopover(false);
 if ($('ktmMembersPopover') && !$('ktmMembersPopover').hidden && !inside('ktmMembersPopover', 'ktmMembersPopList') && !inside('ktmMembersPopover', 'ktmMembersPopClose') && !(document.querySelector('.ktm-member-rep-btn') && target.closest && target.closest('.ktm-member-rep-btn'))) closeKtmMembersPopover(false);
});
ktmApplyToolbarVisibility();
// Track M2: the HubBot room header bell needs its own click path because the
// generic ktmNotifyBtn handler skips peers missing from peers() (virtual HubBot).
if ($('ktmNotifyBtn') && !$('ktmNotifyBtn').dataset.hubBotNotifyHook) {
 $('ktmNotifyBtn').dataset.hubBotNotifyHook = '1';
 $('ktmNotifyBtn').addEventListener('click', () => {
  const hbCfg = roomConfig(activeRoomId);
  if (!hbCfg || hbCfg.type !== 'direct' || !Array.isArray(hbCfg.members) || hbCfg.members[0] !== 'hubbot') return;
  if (peers().some(p => p && p.id === 'hubbot')) return;
  void toggleHubBotNotifyMute($('ktmNotifyBtn'));
 });
}
