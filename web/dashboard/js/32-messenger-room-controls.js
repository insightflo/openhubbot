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
// Mobile web hidden-rooms toggle: reveal hidden rooms in the list (persisted in localStorage).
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
     ? t('완료 주제방 목록에 다시 보이기', 'Restore the completed topic room to the list')
     : t('완료 주제방 목록에서 숨기기', 'Hide the completed topic room from the list');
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
  const addLbl = t(directEntry.cfg.name + '에 새 사이드 채팅(주제방) 만들기', 'Create a new side chat (topic room) with ' + directEntry.cfg.name);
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
   addBotBtn.addEventListener('click', () => { closeMessengerIfOpenForNav(); openRegisterModal('peer'); });
   acts.append(addBotBtn);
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
  taskSec.append(el('span','ktm-room-sec-title',t('📋 주제방','📋 Topic Rooms')));
  const taskSecActs = el('div','ktm-task-room-sec-acts');
  const autoHideBtn = el('button', 'ktm-task-room-chip', totalCompletedTaskRooms > 0 ? t('완료 자동숨김 (' + totalCompletedTaskRooms + ')', 'Auto-hide done (' + totalCompletedTaskRooms + ')') : t('완료 자동숨김', 'Auto-hide done'));
  autoHideBtn.type = 'button';
  autoHideBtn.id = 'ktmAutoHideCompletedBtn';
  autoHideBtn.setAttribute('aria-pressed', String(hiddenTaskRoomPrefs.auto_hide_completed));
  const autoHideLbl = hiddenTaskRoomPrefs.auto_hide_completed
   ? t('완료 주제방 자동숨김 끄기', 'Turn off auto-hide for completed topic rooms')
   : t('완료 주제방 자동숨김 켜기', 'Turn on auto-hide for completed topic rooms');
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
   showToast(nextAuto ? t('완료 주제방 자동숨김을 켰습니다.', 'Enabled auto-hide for completed topic rooms.') : t('완료 주제방 자동숨김을 껐습니다.', 'Disabled auto-hide for completed topic rooms.'), 'success');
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
   addBtn.addEventListener('click', () => { closeMessengerIfOpenForNav(); openRegisterModal('peer'); });
   acts.append(addBtn);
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
function hubBotNotifyModeState() {
 const realPeer = peers().find(p => p && p.id === 'hubbot');
 if (realPeer) return peerNotifyMode(realPeer);
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 if (hb && typeof hb.notify_mode === 'string') return normalizeNotifyModeValue(hb.notify_mode);
 if (hb && typeof hb.notify_muted === 'boolean') return hb.notify_muted ? 'off' : 'all';
 try {
  const storedMode = localStorage.getItem('peers_bridge.ktmHubBotNotifyMode');
  if (storedMode) return normalizeNotifyModeValue(storedMode);
  return localStorage.getItem('peers_bridge.ktmHubBotNotifyMuted') === '1' ? 'off' : 'all';
 } catch (e) { return 'all'; }
}
function hubBotNotifyMutedState() {
 return hubBotNotifyModeState() === 'off';
}
async function toggleHubBotNotifyMute(buttonEl) {
 const nextMode = hubBotNotifyMutedState() ? 'all' : 'off';
 await setPeerNotifyMode('hubbot', nextMode, buttonEl, 'ktmStatus');
}
function syncNotifyModeSegmentedControl(cfg, directPeer) {
 const chips = $('ktmChips');
 if (!chips || typeof chips.querySelector !== 'function') return;
 let wrap = chips.querySelector('[data-notify-mode-seg="1"]');
 const show = Boolean(cfg && cfg.type === 'direct' && directPeer && !isHuman(directPeer));
 if (!show) {
  if (wrap) {
   if (typeof wrap.remove === 'function') wrap.remove();
   else if (wrap.parentNode) wrap.parentNode.removeChild(wrap);
  }
  return;
 }
 if (!wrap) {
  wrap = document.createElement('div');
  wrap.className = 'ktm-notify-mode-seg';
  wrap.setAttribute('data-notify-mode-seg', '1');
  wrap.setAttribute('role', 'group');
  wrap.setAttribute('aria-label', t('알림 모드', 'Alert mode'));
  for (const mode of NOTIFY_MODE_VALUES) {
   const btn = document.createElement('button');
   btn.type = 'button';
   btn.className = 'ktm-notify-mode-pill';
   btn.dataset.notifyMode = mode;
   btn.textContent = notifyModeLabel(mode);
   btn.setAttribute('aria-pressed', 'false');
   btn.addEventListener('click', ev => {
    ev.stopPropagation();
    const targetPeer = wrap._peerRef;
    if (!targetPeer) return;
    const allPills = wrap.querySelectorAll ? Array.from(wrap.querySelectorAll('button[data-notify-mode]')) : [btn];
    void setPeerNotifyMode(isHubBot(targetPeer) ? 'hubbot' : targetPeer, mode, allPills, 'ktmStatus');
   });
   wrap.append(btn);
  }
  chips.append(wrap);
 }
 wrap._peerRef = directPeer;
 const currentMode = isHubBot(directPeer) ? hubBotNotifyModeState() : peerNotifyMode(directPeer);
 wrap.setAttribute('aria-label', t('알림 모드', 'Alert mode'));
 const buttons = wrap.querySelectorAll ? wrap.querySelectorAll('button[data-notify-mode]') : [];
 for (const btn of buttons) {
  const mode = btn.dataset.notifyMode;
  const active = mode === currentMode;
  btn.textContent = notifyModeLabel(mode);
  btn.setAttribute('aria-pressed', String(active));
  btn.classList.toggle('is-active', active);
 }
 if (typeof syncKtmChipsVisibility === 'function') syncKtmChipsVisibility();
}
// Cold-start hydration: the hub snapshot's hubbot object carries no mute flag,
// so once peers are live we read the broker's top-level virtual peer view
// (GET /api/peers -> hubbot_peer.notify_mode / notify_muted) and seed the local store.
let hubBotNotifyMutedHydrationDone = false;
async function hydrateHubBotNotifyMutedFromBroker() {
 if (hubBotNotifyMutedHydrationDone || !peers().length) return;
 hubBotNotifyMutedHydrationDone = true;
 try {
  const data = await api('/api/peers');
  const virtual = data && typeof data === 'object' ? data.hubbot_peer : null;
  if (!virtual || typeof virtual !== 'object') return;
  if (peers().some(p => p && p.id === 'hubbot')) return;
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  if (hb && (typeof hb.notify_mode === 'string' || typeof hb.notify_muted === 'boolean')) return;
  const nextMode = typeof virtual.notify_mode === 'string'
   ? normalizeNotifyModeValue(virtual.notify_mode)
   : (virtual.notify_muted === true ? 'off' : 'all');
  const next = nextMode === 'off' ? '1' : '0';
  let current = '0';
  let currentMode = 'all';
  try {
   current = localStorage.getItem('peers_bridge.ktmHubBotNotifyMuted') === '1' ? '1' : '0';
   currentMode = localStorage.getItem('peers_bridge.ktmHubBotNotifyMode') || (current === '1' ? 'off' : 'all');
  } catch (e) {}
  if (next === current && nextMode === currentMode) return;
  try {
   localStorage.setItem('peers_bridge.ktmHubBotNotifyMode', nextMode);
   localStorage.setItem('peers_bridge.ktmHubBotNotifyMuted', next);
  } catch (e) { return; }
  renderMessengerRooms({ force: true });
  renderMessengerIfOpen();
 } catch (e) { /* best-effort hydration; the local seed stays untouched */ }
}
function syncMessengerHeaderActions(cfg, directPeer, isHistory, isPeerPair) {
 if (typeof syncTaskRoomHideHeaderBtn === 'function') syncTaskRoomHideHeaderBtn(cfg);
 if (typeof syncGroupRoomArchiveHeaderBtn === 'function') syncGroupRoomArchiveHeaderBtn(cfg);
 if (typeof syncTaskHeaderReviewControls === 'function') syncTaskHeaderReviewControls(cfg && cfg.id);
 if (typeof syncNotifyModeSegmentedControl === 'function') syncNotifyModeSegmentedControl(cfg, directPeer);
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
  const splitTitle = t('주제방으로 분리', 'Split to Topic Room');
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
