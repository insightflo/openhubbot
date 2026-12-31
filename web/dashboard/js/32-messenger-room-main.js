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
  $('ktmSenderTag').textContent = me ? t('보내는 사람: 나 (' + text(me.alias) + ')', 'Sender: Me (' + text(me.alias) + ')') : t('보내는 사람: Dashboard (답장 불가 · 좌측에서 "나" 등록)', 'Sender: Dashboard (no replies · register "Me" on the left)');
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
 if (typeof maybeRefreshKtmDecisionBarOnRoomMessages === 'function') {
  maybeRefreshKtmDecisionBarOnRoomMessages(cfg.id, raw);
 }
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
  ...timeline.map(it => text(it.id) + ':' + text(it.text).slice(-60) + ':' + (it.ids ? it.ids.join(',') : '') + ':' + it.undelivered + ':' + text(it.unanswered_cleared_at || '') + ':' + (it.recipients || []).map(r => text(r.replied_at || '') + '/' + text(r.unanswered_cleared_at || '')).join(',') + ':' + unansweredMinutesForMsg(it) + ':' + (typeof threadIndex !== 'undefined' && threadIndex ? (threadIndex.getCount(it) + ':' + threadIndex.getLatestReplyId(it)) : '')),
 ].join('|');
 const prevScrollHeight = log.scrollHeight, prevScrollTop = log.scrollTop;
 const wasNearBottom = !preserveScroll && (scrollToBottom || (log.scrollHeight - log.scrollTop - log.clientHeight < 64));
 const needsMessageRebuild = scrollToBottom || log.dataset.renderSig !== msgSig;
 if (!needsMessageRebuild) {
  syncTypingHost(log, typingPeers);
  if (typeof syncJobCards === 'function') syncJobCards(cfg, timeline);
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
    const splitBtnLabel = t('이 메시지부터 주제방으로 분리', 'Split to topic room from here');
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
 if (typeof syncJobCards === 'function') syncJobCards(cfg, timeline);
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
 if (typeof syncKtmDecisionBarForRoom === 'function') void syncKtmDecisionBarForRoom(activeRoomId, opts && opts.focusDecisionId ? opts.focusDecisionId : null);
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
 if ($('ktmJobPanel') && !$('ktmJobPanel').hidden) {
  event.preventDefault();
  if (typeof closeJobPanel === 'function') closeJobPanel(true);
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
 if (typeof leaveJobCards === 'function') leaveJobCards();
 resetAutoReadBaseline();
 if (voiceCallState.active) void endVoiceCall({ silent: true });
});
// --- Mobile Web Room List: HubBot+pinned top strip, "더보기" vertical list, hidden-rooms toggle ---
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
 btn.textContent = t('숨긴 방 보기', 'Show hidden rooms');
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
