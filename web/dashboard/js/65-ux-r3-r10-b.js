 // --- R6-10 UX Runtime Wiring (#55-#99) ---
 const _r6Storage = typeof localStorage !== 'undefined' ? localStorage : null;
 const msgReactionsStore = createMsgReactionsStore(_r6Storage, 'peers_bridge.msgReactions');
 const onboardingStore = createOnboardingStore(_r6Storage);
 const offlineOutboxStore = createOfflineOutboxStore(_r6Storage, 'peers_bridge.offlineOutbox');
 const cmdRecentStore = createRecentCommandsStore(_r6Storage, 'peers_bridge.cmdRecent', 5);
 const roomWindowLimits = new Map();
 let ktmReactionFilterOnly = false;
 let ttsRate = normalizeTtsRate(_r6Storage ? _r6Storage.getItem('peers_bridge.ttsRate') : 1);
 let linearChordState = null;
 let kbSelectedBoardIdx = -1;
 let lastNetRttMs = null;
 let lastNetSyncAt = 0;
 let lastNetConnected = false;
 let lastNetLabel = '';
 let zenModeEnabled = normalizeZenModePref(_r6Storage ? _r6Storage.getItem('peers_bridge.zenMode') : '0');
 let quietHoursCfg = (() => {
  try {
   const raw = _r6Storage && _r6Storage.getItem('peers_bridge.quietHours');
   const parsed = raw ? JSON.parse(raw) : null;
   if (parsed && typeof parsed === 'object') return { enabled: Boolean(parsed.enabled), start: String(parsed.start || '22:00'), end: String(parsed.end || '07:00') };
  } catch {}
  return { enabled: false, start: '22:00', end: '07:00' };
 })();
 let boardMultiFilterCriteria = { status: 'all', priority: 'all', assignee: 'all', age: 'all', hasChecklist: 'all' };
 let topoCtxPeerId = '';
 let todayOverviewReturnFocus = null;
 let todayOverviewSuppressRestore = false;

 // #89 Screen-Reader Live Region helper
 function announceSr(message) {
  const region = $('srLiveRegion');
  if (!region) return;
  const txt = text(message).trim();
  if (!txt) return;
  region.textContent = '';
  requestAnimationFrame(() => { region.textContent = txt; });
 }

 // #97 Cross-Feature Deep-Link Polish
 function navigateToWorkspaceTarget(target) {
  if (!target || typeof target !== 'object') return;
  if ($('globalSearchDialog') && $('globalSearchDialog').open && typeof closeGlobalSearch === 'function') closeGlobalSearch(false);
  if ($('activityFeedDialog') && $('activityFeedDialog').open && typeof closeActivityFeedDialog === 'function') closeActivityFeedDialog(false);
  if ($('todayOverviewDialog') && $('todayOverviewDialog').open) closeTodayOverviewDialog(false);
  if ($('cmdPaletteDialog') && $('cmdPaletteDialog').open && typeof closeCommandPalette === 'function') closeCommandPalette(false);
  if ($('getStartedDialog') && $('getStartedDialog').open && typeof closeGetStartedDialog === 'function') closeGetStartedDialog(false);
  if ($('hostCliManagerDialog') && $('hostCliManagerDialog').open && typeof closeHostCliManagerDialog === 'function') closeHostCliManagerDialog(false);
  if ($('botAvatarDialog') && $('botAvatarDialog').open && typeof closeBotAvatarDialog === 'function') closeBotAvatarDialog(false);
  if (target.type === 'object_thread') {
   void openObjectThread(target.objectKind, target.objectId);
   if (target.msgId != null && typeof jumpToMessageBubble === 'function') {
    setTimeout(() => jumpToMessageBubble(target.msgId), 360);
   }
  } else if (target.type === 'room' || target.type === 'message') {
   openMessengerRoom(target.roomId || 'all', { explicitJump: target.msgId != null });
   if (target.msgId != null && typeof jumpToMessageBubble === 'function') {
    requestAnimationFrame(() => jumpToMessageBubble(target.msgId));
    setTimeout(() => jumpToMessageBubble(target.msgId), 260);
   }
  } else if (target.type === 'task') {
   closeMessengerIfOpenForNav();
   if (target.taskId != null && typeof focusBoardTask === 'function') {
    focusBoardTask(target.taskId);
    requestAnimationFrame(() => { if (typeof openTaskInspector === 'function') openTaskInspector(target.taskId); });
   } else {
    setBoardMode(true);
   }
  } else if (target.type === 'peer') {
   closeMessengerIfOpenForNav();
   setBoardMode(false);
   if (typeof setScheduleMode === 'function' && scheduleOpen) setScheduleMode(false);
   if (target.peerId && typeof selectPeer === 'function') selectPeer(target.peerId);
  } else if (target.type === 'board') {
   closeMessengerIfOpenForNav();
   setBoardMode(true);
  } else if (target.type === 'schedule') {
   closeMessengerIfOpenForNav();
   if (typeof setScheduleMode === 'function') setScheduleMode(true);
  } else if (target.type === 'topology') {
   closeMessengerIfOpenForNav();
   setBoardMode(false);
   if (typeof setScheduleMode === 'function' && scheduleOpen) setScheduleMode(false);
  } else if (target.type === 'today') {
   openTodayOverviewDialog();
  }
 }

 // #55 Linear j/k list nav & chord shortcuts
 function stepLinearListSelection(delta) {
  const mDlg = $('messengerDialog');
  if (mDlg && mDlg.open) {
   const roomBtns = [...($('ktmRoomList') ? $('ktmRoomList').querySelectorAll('.ktm-room-item[data-room-id]') : [])];
   if (!roomBtns.length) return false;
   const curIdx = roomBtns.findIndex(b => b.dataset.roomId === activeRoomId);
   const nextIdx = curIdx >= 0 ? (curIdx + delta + roomBtns.length) % roomBtns.length : 0;
   const nextId = roomBtns[nextIdx] && roomBtns[nextIdx].dataset.roomId;
   if (nextId && typeof selectMessengerRoom === 'function') selectMessengerRoom(nextId);
   return true;
  }
  if (boardOpen) {
   const cards = [...document.querySelectorAll('#boardSpace .task-card, #boardSpace .board-list-row, #boardSpace .btl-row')].filter(n => n.offsetParent !== null);
   if (!cards.length) return false;
   cards.forEach(c => c.classList.remove('is-kb-selected'));
   kbSelectedBoardIdx = kbSelectedBoardIdx < 0 ? 0 : (kbSelectedBoardIdx + delta + cards.length) % cards.length;
   const picked = cards[kbSelectedBoardIdx];
   if (picked) {
    picked.classList.add('is-kb-selected');
    if (typeof picked.scrollIntoView === 'function') picked.scrollIntoView({ block: 'nearest' });
   }
   return true;
  }
  return false;
 }
 function dispatchLinearKeyboardShortcut(event) {
  const blockingModalOpen = Boolean(
   ($('cmdPaletteDialog') && $('cmdPaletteDialog').open)
   || ($('globalSearchDialog') && $('globalSearchDialog').open)
   || ($('taskDialog') && $('taskDialog').open)
   || ($('shortcutCheatsheetDialog') && $('shortcutCheatsheetDialog').open)
   || ($('activityFeedDialog') && $('activityFeedDialog').open)
   || ($('todayOverviewDialog') && $('todayOverviewDialog').open)
   || ($('scheduleEditDialog') && $('scheduleEditDialog').open)
   || ($('tokenDialog') && $('tokenDialog').open)
  );
  if (scheduleOpen && !linearChordState && !blockingModalOpen && !isTypingElement(document.activeElement) && String(event.key || '').toLowerCase() === 't') {
   event.preventDefault();
   if (typeof jumpScheduleToToday === 'function') jumpScheduleToToday();
   return true;
  }
  const res = handleLinearShortcut(event.key, linearChordState, isTypingElement(document.activeElement) || blockingModalOpen);
  linearChordState = res.nextChord;
  if (!res.action) return false;
  event.preventDefault();
  if (res.action === 'nav_next') return stepLinearListSelection(1);
  if (res.action === 'nav_prev') return stepLinearListSelection(-1);
  if (res.action === 'create_task') { if (typeof openTaskDialog === 'function') openTaskDialog(null); return true; }
  if (res.action === 'nav_board') { navigateToWorkspaceTarget({ type: 'board' }); return true; }
  if (res.action === 'nav_schedule') { navigateToWorkspaceTarget({ type: 'schedule' }); return true; }
  if (res.action === 'nav_messenger') { navigateToWorkspaceTarget({ type: 'room', roomId: activeRoomId || 'all' }); return true; }
  if (res.action === 'nav_topology') { navigateToWorkspaceTarget({ type: 'topology' }); return true; }
  if (res.action === 'nav_today') { navigateToWorkspaceTarget({ type: 'today' }); return true; }
  return false;
 }

 // #57 Floating TTS Audio Mini-Player Bar
 function syncKtmTtsBar() {
  const bar = $('ktmTtsBar'), st = $('ktmTtsStatus'), spd = $('ktmTtsSpeedBtn');
  if (spd) spd.textContent = ttsRate + 'x';
  if (!bar) return;
  const active = activeTtsState !== 'idle';
  bar.hidden = !active;
  if (st && active) st.textContent = activeTtsState === 'loading' ? t('음성 준비 중…', 'Preparing audio…') : t('음성 읽는 중 (' + ttsRate + 'x)', 'Speaking (' + ttsRate + 'x)');
 }
 if ($('ktmTtsSpeedBtn')) {
  $('ktmTtsSpeedBtn').addEventListener('click', () => {
   ttsRate = nextTtsRate(ttsRate);
   try { if (_r6Storage) _r6Storage.setItem('peers_bridge.ttsRate', String(ttsRate)); } catch {}
   if (activeTtsAudio) activeTtsAudio.playbackRate = ttsRate;
   syncKtmTtsBar();
   showToast(t('음성 속도: ' + ttsRate + 'x', 'TTS speed: ' + ttsRate + 'x'), 'success');
  });
 }
 if ($('ktmTtsStopBtn')) $('ktmTtsStopBtn').addEventListener('click', () => stopActiveTts());
 syncKtmTtsBar();

 // #58 Reaction filter button
 if ($('ktmReactionFilterBtn')) {
  $('ktmReactionFilterBtn').addEventListener('click', () => {
   ktmReactionFilterOnly = !ktmReactionFilterOnly;
   $('ktmReactionFilterBtn').setAttribute('aria-pressed', String(ktmReactionFilterOnly));
   renderMessengerMain(false, false);
  });
 }

 // #59 Executive Briefing Export
 function collectExecutiveSnapshot() {
  return {
   generatedAt: new Date().toISOString(),
   rooms: lastMessengerRoomEntries || [],
   approvals: (displayed && Array.isArray(displayed.approvals)) ? displayed.approvals : [],
   tasks: boardTasks(),
   bots: botPeers().map(p => ({ id: p.id, alias: peerLabel(p), online: online(p), role: p.role || 'bot' })),
  };
 }
 function exportExecutiveBriefing() {
  const md = buildExecutiveBriefingMarkdown(collectExecutiveSnapshot());
  if (typeof copyPlainText === 'function') copyPlainText(md, $('exportBriefingBtn'));
  try {
   const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
   const url = URL.createObjectURL(blob);
   const a = document.createElement('a');
   a.href = url;
   a.download = 'peers-bridge-briefing-' + new Date().toISOString().slice(0, 10) + '.md';
   a.click();
   setTimeout(() => { try { URL.revokeObjectURL(url); } catch {} }, 800);
  } catch {}
  showToast(t('📄 실행 브리핑을 복사·내보냈습니다', '📄 Executive briefing copied & downloaded'), 'success');
 }
 if ($('exportBriefingBtn')) $('exportBriefingBtn').addEventListener('click', exportExecutiveBriefing);

 // #65 Topology Minimap & Zoom Presets
 function renderTopologyMinimap() {
  const mmSvg = $('topoMinimapSvg');
  if (!mmSvg) return;
  mmSvg.replaceChildren();
  const entries = [];
  const onlineById = new Map(peers().map(p => [p.id, online(p)]));
  for (const [id, pt] of paths.entries()) {
   entries.push({ id, x: pt.x, y: pt.y, online: Boolean(onlineById.get(id)), selected: id === selected });
  }
  const pts = computeMinimapPoints(entries, topologyBounds, 140, 96);
  mmSvg.append(svg('circle', { cx: 70, cy: 48, r: 5, fill: '#2dd4bf', opacity: '0.85' }));
  for (const p of pts) {
   mmSvg.append(svg('circle', { cx: p.x, cy: p.y, r: p.selected ? 4.5 : 3, fill: p.selected ? '#38bdf8' : (p.online ? '#10b981' : '#64748b') }));
  }
 }
 if ($('topoZoomFitBtn')) $('topoZoomFitBtn').addEventListener('click', () => { atFit = true; camera = fitCamera(topologySize); fitRefWidth = camera.w; applyCamera(); });
 if ($('topoZoomOnlineBtn')) {
  $('topoZoomOnlineBtn').addEventListener('click', () => {
   const entries = [...paths.entries()].map(([id, pt]) => ({ id, x: pt.x, y: pt.y }));
   const onlineIds = new Set(peers().filter(online).map(p => p.id));
   const ob = computeOnlineBounds(entries, onlineIds, topologyBounds);
   if (ob) { atFit = false; camera = fitCameraForBounds(ob, topologySize); applyCamera(); }
  });
 }
 if ($('topoZoomResetBtn')) {
  $('topoZoomResetBtn').addEventListener('click', () => {
   atFit = true;
   camera = fitCamera(topologySize);
   fitRefWidth = camera.w;
   applyCamera();
  });
 }

 // #66 Topology Node Hover Tooltip & Context Menu
 function showTopoTooltip(peer, ev) {
  const tip = $('topoTooltip');
  if (!tip || !peer) return;
  const act = peerActivity(peer);
  tip.replaceChildren();
  tip.append(el('strong', '', peerLabel(peer)));
  tip.append(document.createTextNode(' · ' + (online(peer) ? t('온라인', 'Online') : t('오프라인', 'Offline'))));
  if (act && act.state !== 'idle') tip.append(el('div', '', act.label + (act.detail ? ' — ' + clipText(act.detail, 40) : '')));
 else if (act && act.presence_reason && act.detail) tip.append(el('div', '', clipText(act.detail, 48)));
  if (num(peer.undelivered_count) > 0) tip.append(el('div', '', t('대기 메시지: ' + num(peer.undelivered_count) + '건', 'Queued: ' + num(peer.undelivered_count))));
  const x = Math.min(window.innerWidth - 250, Math.max(8, (ev ? ev.clientX : 80) + 14));
  const y = Math.min(window.innerHeight - 90, Math.max(8, (ev ? ev.clientY : 80) + 14));
  tip.style.left = x + 'px';
  tip.style.top = y + 'px';
  tip.hidden = false;
 }
 function hideTopoTooltip() { const tip = $('topoTooltip'); if (tip) tip.hidden = true; }
 function closeTopoContextMenu() { const m = $('topoContextMenu'); if (m) m.hidden = true; topoCtxPeerId = ''; }
 function openTopoContextMenu(peer, ev) {
  const m = $('topoContextMenu');
  if (!m || !peer) return;
  if (ev) { ev.preventDefault(); ev.stopPropagation(); }
  hideTopoTooltip();
  topoCtxPeerId = peer.id;
  const x = Math.min(window.innerWidth - 190, Math.max(8, (ev ? ev.clientX : 100)));
  const y = Math.min(window.innerHeight - 170, Math.max(8, (ev ? ev.clientY : 100)));
  m.style.left = x + 'px';
  m.style.top = y + 'px';
  m.hidden = false;
  const firstBtn = $('topoCtxChatBtn');
  if (firstBtn) firstBtn.focus();
 }
 document.addEventListener('click', ev => {
  const m = $('topoContextMenu');
  if (m && !m.hidden && !m.contains(ev.target)) closeTopoContextMenu();
  const bmf = $('boardMultiFilterPopover'), bmfWrap = $('boardMultiFilterWrap');
  if (bmf && !bmf.hidden && bmfWrap && !bmfWrap.contains(ev.target)) closeBoardMultiFilter(false);
 });
 if ($('topoCtxChatBtn')) $('topoCtxChatBtn').addEventListener('click', () => { const pid = topoCtxPeerId; closeTopoContextMenu(); if (pid) navigateToWorkspaceTarget({ type: 'room', roomId: 'direct:' + pid }); });
 if ($('topoCtxTasksBtn')) $('topoCtxTasksBtn').addEventListener('click', () => { const pid = topoCtxPeerId; closeTopoContextMenu(); boardAssigneeFilter = pid || ''; boardUnassignedOnly = false; navigateToWorkspaceTarget({ type: 'board' }); renderBoard(); });
 if ($('topoCtxInterruptBtn')) {
  $('topoCtxInterruptBtn').addEventListener('click', async () => {
   const pid = topoCtxPeerId; closeTopoContextMenu();
   if (!pid) return;
   try { await api('/api/peers/' + encodeURIComponent(pid) + '/interrupt', { method: 'POST', body: '{}' }); showToast(t('⏹ 중단 요청을 보냈습니다', '⏹ Interrupt requested'), 'success'); }
   catch (err) { showToast(err && err.message ? err.message : t('중단 요청 실패', 'Interrupt failed'), 'warn'); }
  });
 }
 if ($('topoCtxMuteBtn')) {
  $('topoCtxMuteBtn').addEventListener('click', async () => {
   const pid = topoCtxPeerId; closeTopoContextMenu();
   const peer = peers().find(p => p.id === pid);
   if (!peer) return;
   try { await api('/api/peers/' + encodeURIComponent(pid), { method: 'PATCH', body: JSON.stringify({ muted: !peer.muted }) }); await refresh(); showToast(t('봇 일시정지 상태를 전환했습니다', 'Toggled bot mute state'), 'success'); }
   catch (err) { showToast(err && err.message ? err.message : t('상태 전환 실패', 'Failed to toggle mute'), 'warn'); }
  });
 }

 // #67 Network & Latency Diagnostics Strip + Manual Reconnect
 const NET_STATE_KO = {
  'LIVE STREAM': '연결됨', LIVE: '연결됨', CONNECTING: '연결하는 중', RECONNECTING: '다시 연결하는 중',
  OFFLINE: '오프라인', 'TOKEN REQUIRED': '토큰 필요', UNAVAILABLE: '허브 응답 없음',
 };
 function updateNetDiagStrip(patch = {}) {
  const prevConn = lastNetConnected;
  if ('connected' in patch) lastNetConnected = Boolean(patch.connected);
  if ('label' in patch && patch.label) lastNetLabel = String(patch.label);
  const sum = formatNetDiagSummary({ connected: lastNetConnected, label: lastNetLabel, rttMs: lastNetRttMs, lastSyncAt: lastNetSyncAt });
  const koState = NET_STATE_KO[sum.stateLabel] || sum.stateLabel;
  if ($('netDiagStatus')) $('netDiagStatus').textContent = t('연결 상태: ' + koState, 'Status: ' + sum.stateLabel);
  if ($('netDiagRtt')) $('netDiagRtt').textContent = sum.rttLabel;
  if ($('netDiagLastSync')) $('netDiagLastSync').textContent = t('최근 동기화: ' + sum.lastSyncLabel, 'Last sync: ' + sum.lastSyncLabel);
  if (typeof syncConnHealthUi === 'function') syncConnHealthUi(lastNetConnected, sum, koState);
  if ('connected' in patch && prevConn !== lastNetConnected) announceSr(t('연결 상태: ' + koState, 'Connection: ' + sum.stateLabel));
 }
 function recordNetSample(rttMs) {
  lastNetRttMs = rttMs;
  lastNetSyncAt = Date.now();
  updateNetDiagStrip();
 }
 if ($('netReconnectBtn')) {
  $('netReconnectBtn').addEventListener('click', () => {
   showToast(t('↻ 허브에 다시 연결하는 중…', '↻ Reconnecting to hub…'), 'success');
   bootstrap();
  });
 }

 // Stage 4 PR-1b: 1-card entry + spotlight tour wiring. The chat room is a modal
 // dialog that would cover the tour and its header targets, so the tour runs on
 // the main shell and HubBot's welcome is only seeded in the background.
 function startOnboardingTour(replay) {
  if (typeof openHubBotTour !== 'function') return false;
  closeGetStartedDialog(false);
  if (replay && typeof resetHubBotTour === 'function') resetHubBotTour();
  if (typeof maybeSeedHubBotWelcome === 'function') void maybeSeedHubBotWelcome();
  return openHubBotTour({
   startStep: 0,
   force: true,
   onComplete: () => { if (typeof openRegisterModal === 'function') openRegisterModal('peer'); },
  });
 }
 // Skipping onboarding also marks the tour skipped; replay clears it again.
 function skipOnboardingTour() {
  try { if (_r6Storage) _r6Storage.setItem('peers_bridge.tourDismissed', '1'); } catch {}
 }

 // #68 / #158-#160 Unified 5-Step Guided Onboarding Checklist Card
 function runOnboardingCardStepAction(stepId) {
  if (stepId === 'hub_connected' || stepId === 'tunnel_ready') {
   openToken(false);
  } else if (stepId === 'first_bot_online') {
   openRegisterModal('peer');
  } else if (stepId === 'first_test_msg') {
   openMessengerRoom(firstUnreadRoomId() || activeRoomId || 'all');
  } else if (stepId === 'rules_configured') {
   if ($('pushToggle')) $('pushToggle').click();
   else if (typeof openCommandPalette === 'function') openCommandPalette();
  }
 }
 function renderOnboardingChecklistCard() {
  const card = $('onboardingChecklistCard'), list = $('onboardingCardList'), prog = $('onboardingProgress');
  if (!card || !list) return;
  const st = onboardingStore.getState();
  const dismissed = st.dismissed || readUnifiedOnboardingDismissed(_r6Storage);
  const wsSnap = typeof buildWorkspaceOnboardingSnapshot === 'function' ? buildWorkspaceOnboardingSnapshot() : {};
  const computed = computeWorkspaceOnboardingSteps(wsSnap);
  const completed = computed.completedCount;
  const total = computed.total;
  const checklistComplete = total > 0 && completed >= total;
  card.hidden = dismissed || checklistComplete;
  if (dismissed || checklistComplete) {
   list.replaceChildren();
   return;
  }
  setKubBtnLabel('onboardingCardTitle', t('빠른 시작 체크리스트', 'Quick Start Checklist'));
  if ($('onboardingHubBotBtn')) {
   $('onboardingHubBotBtn').hidden = !hubBotSnapshot();
   $('onboardingHubBotBtn').textContent = t('허브봇 대화 열기', 'Open HubBot chat');
   $('onboardingHubBotBtn').setAttribute('aria-label', t('허브봇 대화 열기', 'Open HubBot chat'));
  }
  if ($('onboardingHubStatus')) {
   const hubStep = computed.steps[0];
   const hubTxt = hubStep.done ? t('허브 연결됨', 'Hub connected') : t('허브 연결 대기 중', 'Waiting for hub');
   const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
   const botTxt = !hb ? t('허브봇 미연결', 'HubBot not available')
    : (hb.online === false ? t('허브봇 꺼짐 · 허브를 bun scripts/start-hub.ts로 켜면 함께 켜져요', 'HubBot is off · start the hub with bun scripts/start-hub.ts to turn it on') : t('허브봇 사용 가능', 'HubBot ready'));
   $('onboardingHubStatus').textContent = hubTxt + ' · ' + botTxt;
   $('onboardingHubStatus').classList.toggle('is-waiting', !hubStep.done);
  }
  if ($('onboardingHeroHint')) {
   $('onboardingHeroHint').textContent = t('허브·허브봇을 먼저 확인하고, 보드·대화방·인박스를 둘러본 뒤 첫 봇을 추가합니다.', 'Check your hub and HubBot, look around Board, Chat and Inbox, then add your first bot.');
  }
  for (const [id, ko, en] of [['onboardingStartTourBtn', '허브봇과 시작하기', 'Start with HubBot'], ['onboardingReplayTourBtn', '투어 다시 보기', 'Replay tour']]) {
   if (!$(id)) continue;
   $(id).textContent = t(ko, en);
   $(id).setAttribute('aria-label', t(ko, en));
  }
  if ($('onboardingMoreSummary')) $('onboardingMoreSummary').textContent = t('다른 방법', 'Other options');
  if (prog) prog.textContent = computed.completedCount + ' / ' + computed.total;
  if ($('onboardingCardProgressTrack')) {
   $('onboardingCardProgressTrack').setAttribute('aria-valuemax', String(computed.total));
   $('onboardingCardProgressTrack').setAttribute('aria-valuenow', String(computed.completedCount));
  }
  if ($('onboardingCardProgressFill')) {
   $('onboardingCardProgressFill').style.transform = 'scaleX(' + computed.progressRatio.toFixed(4) + ')';
  }
  if ($('onboardingReopenGuideBtn')) {
   $('onboardingReopenGuideBtn').textContent = t('가이드 다시 열기', 'Re-open Setup Guide');
   $('onboardingReopenGuideBtn').setAttribute('aria-label', t('설정 가이드 다시 열기', 'Re-open setup guide'));
  }
  if ($('onboardingQuickStartBtn')) {
   $('onboardingQuickStartBtn').textContent = t('빠른 시작', 'Quick start');
   $('onboardingQuickStartBtn').setAttribute('aria-label', t('빠른 시작', 'Quick start'));
  }
  if ($('onboardingDismissBtn')) {
   $('onboardingDismissBtn').textContent = t('닫기', 'Dismiss');
   $('onboardingDismissBtn').setAttribute('aria-label', t('시작 체크리스트 닫기', 'Dismiss onboarding checklist'));
  }
  list.replaceChildren();
  for (const step of computed.steps) {
   const isDone = Boolean(step.done);
   const btn = el('button', 'ob-card-item ob-card-item-btn' + (isDone ? ' is-done' : (step.active ? ' is-active' : '')));
   btn.type = 'button';
   btn.dataset.stepId = step.id;
   btn.setAttribute('aria-pressed', String(isDone));
   const titleTxt = t(step.titleKo, step.titleEn);
   const actTxt = t(step.actionLabelKo, step.actionLabelEn);
   btn.setAttribute('aria-label', titleTxt + ' — ' + actTxt);
   btn.append(
    el('span', '', (isDone ? '✅ ' : '○ ') + titleTxt),
    el('span', 'ob-card-item-act', isDone ? t('완료', 'Done') : (actTxt + ' →'))
   );
   btn.addEventListener('click', () => runOnboardingCardStepAction(step.id));
   list.append(btn);
  }
 }
 function markOnboardingMilestone(step) { onboardingStore.complete(step); renderOnboardingChecklistCard(); }
 if ($('onboardingReopenGuideBtn')) $('onboardingReopenGuideBtn').addEventListener('click', () => openOnboardingDialog(1));
 if ($('onboardingQuickStartBtn')) $('onboardingQuickStartBtn').addEventListener('click', () => openGetStartedDialog($('onboardingQuickStartBtn')));
 if ($('onboardingDismissBtn')) $('onboardingDismissBtn').addEventListener('click', () => { writeUnifiedOnboardingDismissed(_r6Storage, true); skipOnboardingTour(); onboardingStore.dismiss(); renderOnboardingChecklistCard(); });
 if ($('onboardingStartTourBtn')) $('onboardingStartTourBtn').addEventListener('click', () => startOnboardingTour(false));
 if ($('onboardingReplayTourBtn')) $('onboardingReplayTourBtn').addEventListener('click', () => startOnboardingTour(true));
 if ($('gsReplayTourBtn')) $('gsReplayTourBtn').addEventListener('click', () => startOnboardingTour(true));
 // Close the menu and park focus on its trigger first, so the tour restores
 // focus to a visible control when it ends.
 if ($('replayTourMenuBtn')) $('replayTourMenuBtn').addEventListener('click', () => {
  closeMoreToolsMenu(false);
  if ($('moreToolsBtn')) $('moreToolsBtn').focus();
  startOnboardingTour(true);
 });
 renderOnboardingChecklistCard();

 // #69 Export / Import Local UI Preferences JSON Backup
 if ($('prefsExportBtn')) {
  $('prefsExportBtn').addEventListener('click', () => {
   const json = exportUiPreferencesJson(_r6Storage);
   try {
    const blob = new Blob([json], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'peers-bridge-ui-prefs.json';
    a.click();
    setTimeout(() => { try { URL.revokeObjectURL(url); } catch {} }, 800);
   } catch {}
   showToast(t('💾 UI 설정 JSON 백업을 내보냈습니다', '💾 Exported UI preferences JSON'), 'success');
  });
 }
 if ($('prefsImportBtn') && $('prefsImportInput')) {
  $('prefsImportBtn').addEventListener('click', () => { $('prefsImportInput').value = ''; $('prefsImportInput').click(); });
  $('prefsImportInput').addEventListener('change', async ev => {
   const file = ev.target.files && ev.target.files[0];
   if (!file) return;
   const content = await file.text();
   const res = validateUiPreferencesImport(content);
   if (!res.ok) { showToast(t('설정 가져오기 실패: ' + res.error, 'Import failed: ' + res.error), 'warn'); return; }
   try {
    for (const [k, v] of Object.entries(res.entries)) { if (_r6Storage) _r6Storage.setItem(k, v); }
    showToast(t('📥 UI 설정 ' + res.count + '건을 복원했습니다', '📥 Restored ' + res.count + ' UI preferences'), 'success');
   } catch {
    showToast(t('설정을 저장할 수 없습니다', 'Could not save imported preferences'), 'warn');
   }
  });
 }

 // #75 Zen / Focus Mode
 function applyZenMode(enabled) {
  zenModeEnabled = Boolean(enabled);
  document.documentElement.classList.toggle('zen-mode', zenModeEnabled);
  if ($('zenModeBtn')) $('zenModeBtn').setAttribute('aria-pressed', String(zenModeEnabled));
  if ($('zenExitBtn')) $('zenExitBtn').hidden = !zenModeEnabled;
  try { if (_r6Storage) _r6Storage.setItem('peers_bridge.zenMode', zenModeEnabled ? '1' : '0'); } catch {}
 }
 function toggleZenMode() {
  applyZenMode(!zenModeEnabled);
  showToast(zenModeEnabled ? t('🧘 집중 모드가 켜졌습니다 (⌘\\ 해제)', '🧘 Zen mode enabled (⌘\\ to exit)') : t('집중 모드가 해제되었습니다', 'Zen mode exited'), 'success');
 }
 if ($('zenModeBtn')) $('zenModeBtn').addEventListener('click', toggleZenMode);
 if ($('zenExitBtn')) $('zenExitBtn').addEventListener('click', () => applyZenMode(false));
 applyZenMode(zenModeEnabled);

 // #76 Multi-Condition Board Filter Builder
 function closeBoardMultiFilter(restoreFocus = false) {
  const pop = $('boardMultiFilterPopover'), btn = $('boardMultiFilterBtn');
  if (pop) pop.hidden = true;
  if (btn) { btn.setAttribute('aria-expanded', 'false'); if (restoreFocus) btn.focus(); }
 }
 function syncBoardMultiFilterUi() {
  const selA = $('bmfAssigneeSelect');
  if (selA) {
   const prev = boardMultiFilterCriteria.assignee || 'all';
   const bots = botPeers();
   if (selA.options.length !== bots.length + 2) {
    selA.replaceChildren();
    const oAll = el('option', '', t('전체', 'All')); oAll.value = 'all';
    const oUn = el('option', '', t('미배정', 'Unassigned')); oUn.value = '__unassigned__';
    selA.append(oAll, oUn);
    for (const b of bots) { const o = el('option', '', peerLabel(b)); o.value = b.id; selA.append(o); }
   }
   selA.value = prev;
  }
  const cnt = countActiveMultiFilters(boardMultiFilterCriteria);
  const badge = $('boardMultiFilterCount');
  if (badge) { badge.textContent = String(cnt); badge.hidden = cnt === 0; }
 }
 if ($('boardMultiFilterBtn')) {
  $('boardMultiFilterBtn').addEventListener('click', () => {
   const pop = $('boardMultiFilterPopover');
   if (!pop) return;
   const nextOpen = pop.hidden;
   pop.hidden = !nextOpen;
   $('boardMultiFilterBtn').setAttribute('aria-expanded', String(nextOpen));
   if (nextOpen) syncBoardMultiFilterUi();
  });
 }
 for (const [id, key] of [['bmfStatusSelect', 'status'], ['bmfPrioritySelect', 'priority'], ['bmfAssigneeSelect', 'assignee'], ['bmfAgeSelect', 'age'], ['bmfChecklistSelect', 'hasChecklist']]) {
  if ($(id)) $(id).addEventListener('change', () => { boardMultiFilterCriteria = { ...boardMultiFilterCriteria, [key]: $(id).value || 'all' }; renderBoard(); });
 }
 if ($('boardMultiFilterClearBtn')) {
  $('boardMultiFilterClearBtn').addEventListener('click', () => {
   boardMultiFilterCriteria = { status: 'all', priority: 'all', assignee: 'all', age: 'all', hasChecklist: 'all' };
   for (const id of ['bmfStatusSelect', 'bmfPrioritySelect', 'bmfAssigneeSelect', 'bmfAgeSelect', 'bmfChecklistSelect']) { if ($(id)) $(id).value = 'all'; }
   renderBoard();
  });
 }
 if ($('boardMultiFilterCloseBtn')) $('boardMultiFilterCloseBtn').addEventListener('click', () => closeBoardMultiFilter(true));

 // #78 Collapsible Pretty-JSON Viewer (strictly safe DOM, max depth <= 8)
 function renderPrettyJsonTreeDom(value, depth = 0, maxDepth = JSON_TREE_MAX_DEPTH) {
  const safeMax = Math.min(JSON_TREE_MAX_DEPTH, Number(maxDepth) || JSON_TREE_MAX_DEPTH);
  if (value === null || typeof value !== 'object') {
   const leaf = el('div', 'kt-json-leaf');
   leaf.textContent = JSON.stringify(value);
   return leaf;
  }
  const isArr = Array.isArray(value);
  const entries = isArr ? value.map((v, i) => [String(i), v]) : Object.entries(value);
  if (depth >= safeMax) {
   return el('div', 'kt-json-leaf', isArr ? ('[… ' + entries.length + ' items]') : ('{… ' + entries.length + ' keys}'));
  }
  const det = document.createElement('details');
  det.open = depth < 2;
  const sm = document.createElement('summary');
  sm.textContent = isArr ? ('Array(' + entries.length + ')') : ('Object{' + entries.length + '}');
  det.append(sm);
  for (const [k, v] of entries.slice(0, 80)) {
   if (v !== null && typeof v === 'object') {
    const child = renderPrettyJsonTreeDom(v, depth + 1, safeMax);
    if (child.tagName === 'DETAILS' && child.firstChild) {
     child.firstChild.textContent = k + ': ' + child.firstChild.textContent;
    }
    det.append(child);
   } else {
    const row = el('div', 'kt-json-leaf');
    row.append(el('span', 'kt-json-key', k + ': '), document.createTextNode(JSON.stringify(v)));
    det.append(row);
   }
  }
  return det;
 }

 // #79 Quiet Hours / DND Schedule
 function syncQuietHoursBtn() {
  const btn = $('quietHoursBtn');
  if (!btn) return;
  btn.setAttribute('aria-pressed', String(Boolean(quietHoursCfg.enabled)));
  const lbl = quietHoursCfg.enabled
   ? t('방해 금지 켜짐 (' + quietHoursCfg.start + '–' + quietHoursCfg.end + ')', 'Quiet Hours ON (' + quietHoursCfg.start + '–' + quietHoursCfg.end + ')')
   : t('방해 금지 시간 켜기', 'Enable Quiet Hours');
  btn.setAttribute('aria-label', lbl);
  btn.title = lbl;
 }
 if ($('quietHoursBtn')) {
  $('quietHoursBtn').addEventListener('click', () => {
   quietHoursCfg = { ...quietHoursCfg, enabled: !quietHoursCfg.enabled };
   try { if (_r6Storage) _r6Storage.setItem('peers_bridge.quietHours', JSON.stringify(quietHoursCfg)); } catch {}
   syncQuietHoursBtn();
   showToast(quietHoursCfg.enabled ? t('🌙 방해 금지 활성화 (' + quietHoursCfg.start + '–' + quietHoursCfg.end + ')', '🌙 Quiet Hours enabled (' + quietHoursCfg.start + '–' + quietHoursCfg.end + ')') : t('방해 금지가 해제되었습니다', 'Quiet Hours disabled'), 'success');
  });
 }
 syncQuietHoursBtn();

 // #85 Persistent Offline Outbox Queue
 function renderKtmOutboxBar() {
  const bar = $('ktmOutboxBar'), txt = $('ktmOutboxText'), listEl = $('ktmOutboxList');
  if (!bar) return;
  const items = offlineOutboxStore.list();
  bar.hidden = items.length === 0;
  if (txt) txt.textContent = t('오프라인 발신 대기: ' + items.length + '건', 'Offline outbox queued: ' + items.length);
  if (!listEl) return;
  if (!items.length) {
   listEl.hidden = true;
   listEl.replaceChildren();
   return;
  }
  const activeItems = activeRoomId ? items.filter(it => it && it.roomId === activeRoomId) : items;
  const shown = (activeItems.length ? activeItems : items).slice(0, 5);
  const frag = document.createDocumentFragment();
  for (const item of shown) {
   const row = el('div', 'ktm-outbox-item');
   row.dataset.outboxId = String(item.id);
   const rawText = text(item.text).replace(/\s+/g, ' ').trim();
   const preview = rawText ? clipText(rawText, 56) : t('(내용 없음)', '(empty)');
   const labelSpan = el('span', 'ktm-outbox-item-text', preview);
   labelSpan.title = rawText || preview;
   const delBtn = el('button', 'ktm-outbox-item-del', '✕');
   delBtn.type = 'button';
   delBtn.title = t('대기 메시지 삭제', 'Remove queued message');
   delBtn.setAttribute('aria-label', t('대기 메시지 삭제', 'Remove queued message'));
   delBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    offlineOutboxStore.remove(item.id);
    if (typeof optimisticRemove === 'function' && typeof optimisticMessages !== 'undefined') {
     optimisticRemove(optimisticMessages, item.roomId, item.id);
     renderMessengerMain(false, true);
    }
    renderKtmOutboxBar();
    showToast(t('대기 메시지를 삭제했습니다', 'Queued message removed'), 'success');
   });
   row.append(labelSpan, delBtn);
   frag.append(row);
  }
  listEl.hidden = shown.length === 0;
  listEl.replaceChildren(frag);
 }
 async function flushOfflineOutbox() {
  const items = offlineOutboxStore.list();
  if (!items.length) { renderKtmOutboxBar(); return; }
  let sentCount = 0;
  for (const item of items) {
   try {
    const me = mePeer();
    const body = { text: item.text, room_id: item.roomId, create_task: Boolean(item.createTask) };
    if (me && me.id) body.from_id = me.id;
    if (item.replyToId != null) body.reply_to_id = item.replyToId;
    if (item.sendTargets && item.sendTargets.length === 1) body.to_id = item.sendTargets[0];
    else if (item.sendTargets && item.sendTargets.length > 1) body.to_ids = item.sendTargets;
    await api('/api/messages', { method: 'POST', body: JSON.stringify(body) });
    offlineOutboxStore.remove(item.id);
    sentCount += 1;
   } catch { break; }
  }
  renderKtmOutboxBar();
  if (sentCount > 0) {
   await refresh();
   renderMessengerIfOpen();
   showToast(t('📤 오프라인 대기 메시지 ' + sentCount + '건을 전송했습니다', '📤 Flushed ' + sentCount + ' queued messages'), 'success');
  }
 }
 if ($('ktmOutboxRetryBtn')) $('ktmOutboxRetryBtn').addEventListener('click', () => { void flushOfflineOutbox(); });
 if ($('ktmOutboxDiscardBtn')) $('ktmOutboxDiscardBtn').addEventListener('click', () => { offlineOutboxStore.clear(); renderKtmOutboxBar(); showToast(t('오프라인 대기열을 비웠습니다', 'Offline outbox cleared'), 'success'); });
 window.addEventListener('online', () => { void flushOfflineOutbox(); });
 renderKtmOutboxBar();

 // #95 Executive Today / Home Overview Modal
 function renderTodayOverview() {
  const kpiGrid = $('todayKpiGrid'), jumpList = $('todayJumpList');
  if (!kpiGrid || !jumpList) return;
  const brief = buildTodayExecutiveBrief(collectExecutiveSnapshot());
  kpiGrid.replaceChildren();
  const kpis = [
   { lbl: t('확인 필요 방', 'Needs-You Rooms'), val: brief.kpis.needsYouRooms },
   { lbl: t('대기 승인', 'Pending Approvals'), val: brief.kpis.pendingApprovals },
   { lbl: t('긴급 업무', 'High Tasks'), val: brief.kpis.highTasks },
   { lbl: t('온라인 봇', 'Online Bots'), val: brief.kpis.onlineBots },
  ];
  for (const k of kpis) {
   const card = el('div', 'today-kpi-card');
   card.append(el('span', 'today-kpi-lbl', k.lbl), el('strong', 'today-kpi-val', String(k.val)));
   kpiGrid.append(card);
  }
  jumpList.replaceChildren();
  if (!brief.jumpItems.length) {
   jumpList.append(el('p', 'empty', t('지금 당장 처리할 긴급 항목이 없습니다.', 'All clear — no urgent items right now.')));
   return;
  }
  for (const item of brief.jumpItems) {
   const row = el('button', 'today-jump-row');
   row.type = 'button';
   let title = String(item.title || '');
   if (title.startsWith('direct:')) {
    const peerId = title.slice('direct:'.length);
    let resolved = '';
    if (typeof roomConfig === 'function' && item.target && item.target.type === 'room' && item.target.roomId === title) {
     const cfg = roomConfig(item.target.roomId);
     const cfgName = String((cfg && cfg.name) || '').trim();
     if (cfgName && cfgName !== peerId) resolved = cfgName;
    }
    if (!resolved && typeof displayName === 'function') {
     const dn = String(displayName(peerId) || '').trim();
     if (dn && dn !== peerId) resolved = dn;
    }
    if (resolved) title = resolved;
   }
   let badge = String(item.meta || '');
   if (item.kind === 'task') {
    badge = typeof taskStatusLabel === 'function' ? taskStatusLabel(item.status) : String(item.meta || '');
   } else if (item.kind === 'room') {
    const unread = Number(item.unread) || 0;
    badge = t('안 읽음 ' + unread + '건', unread + ' unread');
   } else if (item.kind === 'approval') {
    badge = t('승인 대기', 'Pending approval');
   }
   let sub = '';
   if (item.kind === 'room') {
    sub = String(item.preview || '');
   } else if (item.kind === 'task') {
    const asg = String(item.assignee || '');
    sub = asg ? (typeof displayName === 'function' ? String(displayName(asg) || asg) : asg) : '';
   } else if (item.kind === 'approval') {
    sub = [item.requester, item.summary].filter(Boolean).map(v => String(v).trim()).filter(Boolean).join(' · ');
   }
   row.setAttribute('aria-label', title + ' · ' + badge);
   const lead = el('span', 'today-item-ico');
   lead.append(createKubaiIcon(item.kind === 'approval' ? 'bell' : (item.kind === 'task' ? 'flame' : 'chat'), { size: 'sm' }));
   const main = el('span', 'today-item-main');
   main.append(el('span', 'today-item-title', title));
   if (sub) main.append(el('span', 'today-item-sub', sub));
   row.append(lead, main, el('span', 'kt-read-chip', badge));
   row.addEventListener('click', () => navigateToWorkspaceTarget(item.target));
   jumpList.append(row);
  }
 }
 function openTodayOverviewDialog(triggerEl = null) {
  const dlg = $('todayOverviewDialog');
  if (!dlg) return;
  const rawAnchor = triggerEl || document.activeElement;
  todayOverviewReturnFocus = typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor(rawAnchor) : rawAnchor;
  todayOverviewSuppressRestore = false;
  renderTodayOverview();
  if (!dlg.open) dlg.showModal();
  if ($('todayOverviewCloseBtn')) $('todayOverviewCloseBtn').focus();
 }
 function closeTodayOverviewDialog(restoreFocus = true) {
  const dlg = $('todayOverviewDialog');
  todayOverviewSuppressRestore = !restoreFocus;
  if (dlg && dlg.open) dlg.close();
 }
 if ($('todayOverviewBtn')) $('todayOverviewBtn').addEventListener('click', () => openTodayOverviewDialog(typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor($('todayOverviewBtn')) : $('todayOverviewBtn')));
 if ($('todayOverviewCloseBtn')) $('todayOverviewCloseBtn').addEventListener('click', () => closeTodayOverviewDialog(true));
 if ($('todayOverviewExportBtn')) $('todayOverviewExportBtn').addEventListener('click', exportExecutiveBriefing);
 if ($('todayOverviewDialog')) {
  $('todayOverviewDialog').addEventListener('click', ev => { if (ev.target === $('todayOverviewDialog')) closeTodayOverviewDialog(true); });
  $('todayOverviewDialog').addEventListener('cancel', ev => { ev.preventDefault(); closeTodayOverviewDialog(true); });
  $('todayOverviewDialog').addEventListener('close', () => {
   const prev = todayOverviewReturnFocus;
   const suppress = todayOverviewSuppressRestore;
   todayOverviewReturnFocus = null;
   todayOverviewSuppressRestore = false;
   if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
    requestAnimationFrame(() => { try { prev.focus(); } catch {} });
   }
  });
 }

 // #96 Command Palette v2 Quick Commands (> task: / > dm @bot:)
 async function runQuickPaletteCommand(qcmd, resolvedTargetId = null) {
  if (!qcmd) return;
  if (qcmd.type === 'task') {
   try {
    const res = await api('/api/tasks', { method: 'POST', body: JSON.stringify({ title: qcmd.title, status: 'queued', priority: 'normal', dispatch: false }) });
    await refresh();
    showToast(t('📌 업무 등록됨: ' + qcmd.title, '📌 Task created: ' + qcmd.title), 'success');
    if (res && res.task && res.task.id) navigateToWorkspaceTarget({ type: 'task', taskId: res.task.id });
   } catch (err) {
    showToast(err && err.message ? err.message : t('업무 등록 실패', 'Failed to create task'), 'warn');
   }
  } else if (qcmd.type === 'dm') {
   const bot = resolveQuickCommandDmTarget(qcmd.botQuery);
   if (!bot) { showToast(t('대상 봇을 찾을 수 없습니다: @' + qcmd.botQuery, 'Bot not found: @' + qcmd.botQuery), 'warn'); return; }
   if (resolvedTargetId && String(bot.id) !== String(resolvedTargetId)) {
    showToast(t('대상 봇이 변경되어 DM 전송을 취소했습니다', 'Recipient changed; DM send cancelled'), 'warn');
    return;
   }
   try {
    const me = mePeer();
    const body = { text: qcmd.message, to_id: bot.id, room_id: 'direct:' + bot.id };
    if (me && me.id) body.from_id = me.id;
    await api('/api/messages', { method: 'POST', body: JSON.stringify(body) });
    await refresh();
    navigateToWorkspaceTarget({ type: 'room', roomId: 'direct:' + bot.id });
    showToast(t('💬 @' + peerLabel(bot) + '에게 DM 전송됨', '💬 Sent DM to @' + peerLabel(bot)), 'success');
   } catch (err) {
    showToast(err && err.message ? err.message : t('DM 전송 실패', 'Failed to send DM'), 'warn');
   }
  }
 }

 // --- Post-v0.8.0: Hippo AI 3-Part Onboarding (#getStartedDialog) & CLI Daemon Manager (#hostCliManagerDialog) ---
 let gsActiveCategory = 'all';
 let gsReturnFocus = null;
 let gsSuppressRestore = false;
 let gsPendingTemplateId = '';

 function buildWorkspaceOnboardingSnapshot() {
  const data = displayed || {};
  const hub = data.hub || {};
  const allBots = botPeers();
  const onlineCount = allBots.filter(online).length;
  const msgs = Array.isArray(data.messages) ? data.messages : [];
  const approvals = Array.isArray(data.approvals) ? data.approvals : [];
  const hubUrl = text(hub.public_url || hub.external_url || location.origin || 'http://127.0.0.1:7899');
  const pushOn = Boolean($('pushToggle') && $('pushToggle').getAttribute('aria-pressed') === 'true');
  const quietOn = Boolean(typeof quietHoursEnabled !== 'undefined' && quietHoursEnabled);
  const sseLive = Boolean(($('sseDot') && !$('sseDot').classList.contains('off')) || displayed);
  return {
   connected: sseLive,
   hubUrl,
   onlineBotsCount: onlineCount,
   messagesCount: msgs.length,
   pushEnabled: pushOn,
   quietHoursEnabled: quietOn,
   approvalsCount: approvals.length,
  };
 }

 function runOnboardingStepAction(stepId) {
  if (stepId === 'hub_connected') {
   closeGetStartedDialog(false);
   if ($('netReconnectBtn')) $('netReconnectBtn').click();
   else bootstrap();
  } else if (stepId === 'tunnel_ready') {
   closeGetStartedDialog(false);
   if ($('tokenButton')) $('tokenButton').click();
  } else if (stepId === 'first_bot_online') {
   closeGetStartedDialog(false);
   openRegisterModal('peer');
  } else if (stepId === 'first_test_msg') {
   closeGetStartedDialog(false);
   openMessengerRoom(firstUnreadRoomId() || activeRoomId || 'all');
  } else if (stepId === 'rules_configured') {
   closeGetStartedDialog(false);
   if ($('pushToggle')) $('pushToggle').click();
  }
 }

 function renderGetStartedQuickPreview() {
  const input = $('gsQuickInput');
  const chips = $('gsPreviewChips');
  if (!chips) return;
  const draft = parseQuickBotDraft(input ? input.value : '');
  chips.replaceChildren();
  const botChip = el('span', 'gs-chip', t('봇 유형: ', 'Bot Type: ') + t(draft.botTypeLabelKo, draft.botTypeLabelEn));
  const transChip = el('span', 'gs-chip', t('전송: ', 'Transport: ') + draft.transport);
  const appChip = el('span', 'gs-chip is-amber', '⚠ ' + t('승인: ', 'Approval: ') + t(draft.approvalLabelKo, draft.approvalLabelEn));
  const pollChip = el('span', 'gs-chip', t('수신: ', 'Polling: ') + t(draft.pollingLabelKo || draft.pollingLabel, draft.pollingLabel));
  chips.append(botChip, transChip, appChip, pollChip);
 }

 function applyOnboardingTemplate(tplId, customDraft = null) {
  const tpl = ONBOARDING_BOT_TEMPLATES.find(x => x.id === tplId) || ONBOARDING_BOT_TEMPLATES[4];
  gsPendingTemplateId = tpl.id;
  closeGetStartedDialog(false);
  const form = $('registerForm');
  if (tpl.id === 'hermes' || tpl.registerKind === 'wizard') {
   setInspectorCollapsed(false); setTab('peers');
   installWizTarget = 'hermes'; installWizStep = 1; installWizDone.clear();
   $('installDetails').open = true;
   if ($('installHermesDetails')) $('installHermesDetails').open = true;
   renderInstallWizard();
   ensureMcpTokenLoaded();
   $('installDetails').scrollIntoView({ block: 'start' });
   return;
  }
  if (tpl.registerKind === 'openbot') {
   openRegisterModal('openbot');
  } else if (tpl.registerKind === 'service') {
   const shared = typeof botAddPreset === 'function' ? botAddPreset(tpl.id) : null;
   openRegisterModal('service', shared ? shared.servicePreset : tpl.presetKey, true);
   if (customDraft && form) {
    const aliasEl = form.elements.namedItem('alias');
    const summaryEl = form.elements.namedItem('summary');
    if (aliasEl && customDraft.alias) aliasEl.value = customDraft.alias;
    if (summaryEl && customDraft.summary) summaryEl.value = customDraft.summary;
   }
  } else {
   openRegisterModal('peer');
   if (form) {
    const aliasEl = form.elements.namedItem('alias');
    const roleEl = form.elements.namedItem('role');
    const summaryEl = form.elements.namedItem('summary');
    if (aliasEl) aliasEl.value = (customDraft && customDraft.alias) || (tpl.id === 'codex' ? 'Codex' : 'Claude-Code');
    if (roleEl) roleEl.value = tpl.id === 'codex' ? 'codex' : 'claude-code';
    if (summaryEl) summaryEl.value = (customDraft && customDraft.summary) || t(tpl.descKo, tpl.descEn);
   }
  }
 }

 async function handleQuickBuilderCreateAndCopy() {
  const input = $('gsQuickInput');
  const draft = parseQuickBotDraft(input ? input.value : '');
  const origin = text(location.origin || 'http://127.0.0.1:7899');
  const activeTok = stripBearerPrefix(typeof effectiveMcpToken === 'function' ? effectiveMcpToken() : '');
  let promptText = '';
  if (draft.botType === 'appbot') {
   promptText = buildAppBotVaultPrompt('<YOUR_PEER_ID>', draft.alias, origin, typeof hasHubAuthConfigured === 'function' ? hasHubAuthConfigured() : Boolean(activeTok));
  } else if (draft.botType === 'cloud') {
   promptText = buildCloudAgentPrompt(draft.alias, { provider: draft.presetKey }, { includeToken: false });
  } else if (draft.presetKey === 'openbot') {
   promptText = buildPeersOpenBotSnippet({ label: draft.alias, includeToken: false });
  } else {
   promptText = buildCliBotAgentSnippet({ cli: draft.presetKey, label: draft.alias, includeToken: false });
  }
  try {
   await navigator.clipboard.writeText(promptText);
   showToast(t('📋 ' + draft.alias + ' 설정 프롬프트를 복사했습니다. 등록 창에서 최종 확인하세요.', '📋 Copied setup prompt for ' + draft.alias + '. Review in the registration modal.'), 'success');
  } catch {
   showToast(t('등록 창에서 설정 프롬프트를 확인·복사하세요.', 'Review and copy the setup prompt in the registration modal.'), 'info');
  }
  applyOnboardingTemplate(draft.presetKey, draft);
 }

 function renderGetStartedDialog() {
  const dlg = $('getStartedDialog');
  if (!dlg) return;
  // Local helpers: applyStaticLang() keeps its own copies function-scoped.
  const setTxt = (sel, ko, en) => { const n = document.querySelector(sel); if (n) n.textContent = t(ko, en); };
  const setPh = (id, ko, en) => { const n = $(id); if (n) n.placeholder = t(ko, en); };
  const computed = computeWorkspaceOnboardingSteps(buildWorkspaceOnboardingSnapshot());
  setTxt('#gsDialogTitle .kub-lbl', '시작하기', 'Get started');
  setTxt('#gsDialogSub', '워크스페이스 점검 · 1줄 봇 빌더 · 템플릿으로 바로 연결', 'Workspace checklist · 1-line bot builder · templates');
  setTxt('#gsSkipSetupBtn', '설정 건너뛰기', 'Skip setup');
  setTxt('#gsReplayTourBtn', '투어 다시 보기', 'Replay tour');
  if ($('gsReplayTourBtn')) $('gsReplayTourBtn').setAttribute('aria-label', t('투어 다시 보기', 'Replay tour'));
  setTxt(
   '#gsChecklistTitle',
   '워크스페이스 설정 (' + computed.completedCount + ' / ' + computed.total + ')',
   'Set up your workspace (' + computed.completedCount + ' of ' + computed.total + ')'
  );
  if ($('gsProgressBadge')) $('gsProgressBadge').textContent = computed.completedCount + ' / ' + computed.total;
  if ($('gsProgressTrack')) $('gsProgressTrack').setAttribute('aria-valuenow', String(computed.completedCount));
  if ($('gsProgressFill')) $('gsProgressFill').style.transform = 'scaleX(' + computed.progressRatio.toFixed(4) + ')';

  const list = $('gsChecklistList');
  if (list) {
   list.replaceChildren();
   computed.steps.forEach((step, idx) => {
    const li = el('li', 'gs-step' + (step.done ? ' is-done' : (step.active ? ' is-active' : ' is-pending')));
    const main = el('div', 'gs-step-main');
    const ico = el('span', 'gs-step-icon', step.done ? '✓' : String(idx + 1));
    ico.setAttribute('aria-hidden', 'true');
    const txt = el('div', 'gs-step-text');
    txt.append(
     el('span', 'gs-step-title', t(step.titleKo, step.titleEn)),
     el('span', 'gs-step-sub', t(step.subtitleKo, step.subtitleEn))
    );
    main.append(ico, txt);
    li.append(main);
    if (step.active) {
     const actBtn = el('button', 'gs-step-act', t(step.actionLabelKo, step.actionLabelEn));
     actBtn.type = 'button';
     actBtn.setAttribute('aria-label', t(step.titleKo + ' — ' + step.actionLabelKo, step.titleEn + ' — ' + step.actionLabelEn));
     actBtn.addEventListener('click', () => runOnboardingStepAction(step.id));
     li.append(actBtn);
    }
    list.append(li);
   });
  }

  setTxt('#gsQuickTitle', '어떤 봇을 연결할까요?', 'Describe the bot or job');
  setPh('gsQuickInput', '예: 매일 뉴스 요약하는 뮤즈 봇, 배포 전 승인 필요 / Claude Code on Mac', 'e.g. Muse bot for daily briefing with approval required / Claude Code on Mac');
  const presetBox = $('gsQuickPresetChips');
  if (presetBox) {
   for (const chip of presetBox.querySelectorAll('button[data-gs-preset]')) {
    const p = GS_QUICK_PRESETS.find(item => item.id === chip.dataset.gsPreset);
    const shared = typeof botAddPreset === 'function' ? botAddPreset(chip.dataset.gsPreset) : null;
    const label = shared || p;
    if (label) setKubBtnLabel(chip, t(label.labelKo, label.labelEn));
   }
  }
  setTxt('#gsQuickCreateBtn', '생성 및 프롬프트 복사', 'Create & Copy Prompt');
  setTxt('#gsReviewNote', '실행 전 모든 설정을 직접 확인합니다 · You review everything before it runs', 'You review everything before it runs');
  renderGetStartedQuickPreview();

  setTxt('#gsTplTitle', '템플릿으로 시작하기', 'Start from a template');
  setTxt('#gsTabAll', '전체', 'All');
  setTxt('#gsTabCloud', '클라우드 봇', 'Cloud Bots');
  setTxt('#gsTabCli', '로컬 CLI', 'Local CLI');
  setTxt('#gsTabAppbot', '앱봇', 'App Bots');
  const tabs = $('gsTemplateTabs');
  if (tabs) {
   for (const tb of tabs.querySelectorAll('button[data-gs-cat]')) {
    tb.setAttribute('aria-selected', String(tb.dataset.gsCat === gsActiveCategory));
   }
  }

  const grid = $('gsTemplateGrid');
  if (grid) {
   grid.replaceChildren();
   const liveIds = new Set(detectOnlineTemplateIds(peers()));
   const items = filterOnboardingTemplates(gsActiveCategory);
   for (const tpl of items) {
    const isSelected = Boolean(gsPendingTemplateId && gsPendingTemplateId === tpl.id);
    const card = el('article', 'gs-tpl-card' + (isSelected ? ' is-selected' : ''));
    card.dataset.tplId = tpl.id;
    card.setAttribute('aria-pressed', String(isSelected));
    const top = el('div', 'gs-tpl-card-top');
    top.append(el('strong', 'gs-tpl-name', t(tpl.nameKo, tpl.nameEn)));
    const isOnline = liveIds.has(tpl.id);
    if (isOnline) {
     top.append(el('span', 'gs-chip is-online', t('● 온라인', '● online')));
    } else {
     top.append(el('span', 'gs-chip', t(tpl.badgeKo, tpl.badgeEn)));
    }
    const desc = el('p', 'gs-tpl-desc', t(tpl.descKo, tpl.descEn));
    const meta = el('div', 'gs-tpl-meta');
    meta.append(el('span', 'gs-head-sub', tpl.transport));
    const useBtn = el('button', 'gs-tpl-use-btn', t('템플릿 사용', 'Use template'));
    useBtn.type = 'button';
    useBtn.setAttribute('aria-pressed', String(isSelected));
    useBtn.setAttribute('aria-label', t(tpl.nameKo + ' 템플릿 사용', 'Use ' + tpl.nameEn + ' template'));
    useBtn.addEventListener('click', () => applyOnboardingTemplate(tpl.id));
    meta.append(useBtn);
    card.append(top, desc, meta);
    grid.append(card);
   }
  }
 }

 function renderGetStartedIfOpen() {
  const dlg = $('getStartedDialog');
  if (dlg && dlg.open) renderGetStartedDialog();
 }

 function openGetStartedDialog(triggerEl = null) {
  const dlg = $('getStartedDialog');
  if (!dlg) return;
  const rawAnchor = triggerEl || document.activeElement;
  gsReturnFocus = typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor(rawAnchor) : rawAnchor;
  gsSuppressRestore = false;
  renderGetStartedDialog();
  if (!dlg.open) dlg.showModal();
  if ($('gsCloseBtn')) $('gsCloseBtn').focus();
 }

 function closeGetStartedDialog(restoreFocus = true) {
  const dlg = $('getStartedDialog');
  gsSuppressRestore = !restoreFocus;
  if (dlg && dlg.open) dlg.close();
 }

 if ($('getStartedBtn')) $('getStartedBtn').addEventListener('click', () => openGetStartedDialog(typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor($('getStartedBtn')) : $('getStartedBtn')));
 if ($('gsCloseBtn')) $('gsCloseBtn').addEventListener('click', () => closeGetStartedDialog(true));
 if ($('gsSkipSetupBtn')) {
  $('gsSkipSetupBtn').addEventListener('click', () => {
   writeUnifiedOnboardingDismissed(_r6Storage, true);
   skipOnboardingTour();
   if (typeof onboardingStore !== 'undefined' && onboardingStore && typeof onboardingStore.dismiss === 'function') onboardingStore.dismiss();
   if (typeof renderOnboardingChecklistCard === 'function') renderOnboardingChecklistCard();
   closeGetStartedDialog(true);
   showToast(t('화면 안내를 건너뛰었어요. 더보기 > 화면 안내 다시 보기에서 언제든 다시 열 수 있어요.', 'Guided tour skipped. Reopen it anytime from More > Replay guided tour.'), 'info');
  });
 }
 if ($('gsQuickPresetChips')) {
  $('gsQuickPresetChips').addEventListener('click', ev => {
   const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-gs-preset]') : null;
   if (!btn) return;
   const preset = GS_QUICK_PRESETS.find(item => item.id === btn.dataset.gsPreset);
   if (!preset) return;
   const input = $('gsQuickInput');
   if (input) {
    input.value = t(preset.promptKo, preset.promptEn);
    input.focus();
   }
   for (const c of $('gsQuickPresetChips').querySelectorAll('button[data-gs-preset]')) {
    c.classList.toggle('is-selected', c === btn);
   }
   renderGetStartedQuickPreview();
  });
 }
 if ($('gsQuickInput')) $('gsQuickInput').addEventListener('input', renderGetStartedQuickPreview);
 if ($('gsQuickCreateBtn')) $('gsQuickCreateBtn').addEventListener('click', () => { void handleQuickBuilderCreateAndCopy(); });
 if ($('gsTemplateTabs')) {
  $('gsTemplateTabs').addEventListener('click', ev => {
   const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-gs-cat]') : null;
   if (!btn) return;
   gsActiveCategory = btn.dataset.gsCat || 'all';
   renderGetStartedDialog();
  });
 }
 if ($('getStartedDialog')) {
  $('getStartedDialog').addEventListener('click', ev => { if (ev.target === $('getStartedDialog')) closeGetStartedDialog(true); });
  $('getStartedDialog').addEventListener('cancel', ev => { ev.preventDefault(); closeGetStartedDialog(true); });
  $('getStartedDialog').addEventListener('close', () => {
   const prev = gsReturnFocus;
   const suppress = gsSuppressRestore;
   gsReturnFocus = null;
   gsSuppressRestore = false;
   if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
    requestAnimationFrame(() => { try { prev.focus(); } catch {} });
   }
  });
 }

 // --- Post-v0.8.0: Host CLI Persistent Daemon Management UI (#hostCliManagerDialog) ---
 let hostCliHostId = '';
 let hostCliDraftBots = [];
 let hostCliReturnFocus = null;
 let hostCliSuppressRestore = false;

 function renderHostCliManagerDialog(resetDraft = false) {
  const dlg = $('hostCliManagerDialog');
  if (!dlg || !hostCliHostId) return;
  const host = peers().find(p => p.id === hostCliHostId);
  const hostName = host ? text(host.alias || host.id) : hostCliHostId;
  const norm = normalizeHostCliState(host || {}, peers());
  if (resetDraft) {
   hostCliDraftBots = norm.bots.map(b => Object.assign({}, b));
  }
  setTxt('#hostCliTitle .kub-lbl', hostName + ' — CLI 데몬 관리', hostName + ' — Manage CLI Daemons');
  setTxt('#hostCliSub', '설치된 CLI 도구를 원격 등록하고 상주 데몬(enabled / cwd / auto_approve)을 제어합니다.', 'Register installed CLIs and configure persistent daemons (enabled / cwd / auto_approve).');
  setTxt('#hostCliInstalledHeading', '설치된 CLI 도구 (host_capabilities.installed_clis)', 'Installed CLIs (host_capabilities.installed_clis)');
  setTxt('#hostCliManagedHeading', '관리 중인 CLI 데몬 (managed_bots / desired_cli_bots)', 'Managed CLI Daemons (managed_bots / desired_cli_bots)');
  setTxt('#hostCliAddManualBtn', '+ CLI 데몬 추가', '+ Add CLI Bot');
  setTxt('#hostCliCancelBtn', '취소', 'Cancel');
  setTxt('#hostCliSaveBtn', '저장 및 적용', 'Save & Apply');

  const fb = $('hostCliFallbackBanner');
  if (fb) {
   fb.hidden = norm.hasCapabilities;
   if (!norm.hasCapabilities) {
    fb.textContent = t(
     '이 호스트가 아직 host_capabilities(설치된 CLI 목록)를 보고하지 않았습니다. 아래 [+ CLI 데몬 추가]로 수동 등록하거나 호스트 데몬을 최신 버전으로 업데이트하세요.',
     'This host has not reported host_capabilities yet. You can still add a CLI daemon manually below or upgrade the host daemon.'
    );
   }
  }

  const instEl = $('hostCliInstalledList');
  if (instEl) {
   instEl.replaceChildren();
   if (!norm.installedClis.length) {
    instEl.append(el('p', 'empty', t('보고된 설치 CLI가 없습니다.', 'No installed CLIs reported yet.')));
   } else {
    for (const item of norm.installedClis) {
     const isAvailable = item.available !== false;
     const card = el('div', 'hcli-cli-card');
     const info = el('div', 'gs-step-text');
     const metaTxt = isAvailable
      ? ((item.version || t('버전 미상', 'version unknown')) + (item.path ? (' · ' + item.path) : ''))
      : t('미설치', 'Not installed');
     info.append(
      el('strong', 'gs-step-title', item.cli),
      el('span', 'hcli-cli-ver', metaTxt)
     );
     const addBtn = el('button', 'gs-tpl-use-btn', isAvailable ? t('+ CLI 봇 등록', '+ Register CLI Bot') : t('미설치', 'Not installed'));
     addBtn.type = 'button';
     addBtn.disabled = !isAvailable;
     addBtn.setAttribute('aria-label', isAvailable
      ? t(item.cli + ' CLI 봇 등록', 'Register ' + item.cli + ' CLI Bot')
      : t(item.cli + ' 미설치', item.cli + ' not installed'));
     addBtn.addEventListener('click', () => {
      if (!isAvailable) return;
      const idx = hostCliDraftBots.length + 1;
      const nextAlias = hostName.replace(/\s+/g, '-') + '-' + item.cli + (idx > 1 ? ('-' + idx) : '');
      hostCliDraftBots.push({
       agent_id: '',
       alias: nextAlias,
       name: nextAlias,
       cli: item.cli,
       enabled: true,
       cwd: text(item.default_cwd || (host && host.cwd) || ''),
       auto_approve: false,
       status: 'pending',
      });
      renderHostCliManagerDialog(false);
     });
     card.append(info, addBtn);
     instEl.append(card);
    }
   }
  }

  const botListEl = $('hostCliBotList');
  if (botListEl) {
   botListEl.replaceChildren();
   if (!hostCliDraftBots.length) {
    botListEl.append(el('p', 'empty', t('등록된 상주 CLI 데몬이 없습니다. 위에서 [+ CLI 봇 등록] 또는 [+ CLI 데몬 추가]를 눌러 시작하세요.', 'No persistent CLI daemons configured yet. Click "+ Register CLI Bot" or "+ Add CLI Bot" to add one.')));
   } else {
    hostCliDraftBots.forEach((bot, idx) => {
     const row = el('div', 'hcli-bot-row');
     const botDisplayName = text(bot.alias || bot.name);
     const nameInp = document.createElement('input');
     nameInp.type = 'text';
     nameInp.className = 'hcli-input';
     nameInp.value = botDisplayName;
     nameInp.placeholder = t('봇 이름', 'Bot name');
     nameInp.setAttribute('aria-label', t('CLI 봇 이름', 'CLI bot name'));
     nameInp.addEventListener('input', () => {
      hostCliDraftBots[idx].alias = nameInp.value;
      hostCliDraftBots[idx].name = nameInp.value;
     });

     const cliSel = document.createElement('select');
     cliSel.className = 'hcli-input';
     cliSel.setAttribute('aria-label', t('CLI 종류', 'CLI tool'));
     for (const optVal of ['claude', 'codex', 'gemini', 'agy', 'pi', 'opencode']) {
      const opt = el('option', '', optVal);
      opt.value = optVal;
      if (optVal === bot.cli) opt.selected = true;
      cliSel.append(opt);
     }
     if (!['claude', 'codex', 'gemini', 'agy', 'pi', 'opencode'].includes(bot.cli) && bot.cli) {
      const customOpt = el('option', '', bot.cli);
      customOpt.value = bot.cli;
      customOpt.selected = true;
      cliSel.append(customOpt);
     }
     cliSel.addEventListener('change', () => { hostCliDraftBots[idx].cli = cliSel.value; });

     const cwdInp = document.createElement('input');
     cwdInp.type = 'text';
     cwdInp.className = 'hcli-input';
     cwdInp.value = text(bot.cwd);
     cwdInp.placeholder = '/path/to/workspace';
     cwdInp.setAttribute('aria-label', t('작업 폴더 (cwd)', 'Working directory (cwd)'));
     cwdInp.addEventListener('input', () => { hostCliDraftBots[idx].cwd = cwdInp.value; });

     const enabledLbl = el('label', 'hcli-check-lbl');
     const enabledChk = document.createElement('input');
     enabledChk.type = 'checkbox';
     enabledChk.checked = Boolean(bot.enabled);
     enabledChk.setAttribute('aria-label', t('데몬 활성화 전환', 'Toggle CLI daemon enabled'));
     const enabledTxt = el('span', '', bot.enabled ? 'ON' : 'OFF');
     enabledChk.addEventListener('change', () => {
      hostCliDraftBots[idx].enabled = enabledChk.checked;
      enabledTxt.textContent = enabledChk.checked ? 'ON' : 'OFF';
     });
     enabledLbl.append(enabledChk, enabledTxt);

     const autoLbl = el('label', 'hcli-check-lbl');
     const autoChk = document.createElement('input');
     autoChk.type = 'checkbox';
     autoChk.checked = Boolean(bot.auto_approve);
     autoChk.setAttribute('aria-label', t('자동 승인 설정', 'Toggle auto_approve'));
     autoChk.addEventListener('change', () => { hostCliDraftBots[idx].auto_approve = autoChk.checked; });
     autoLbl.append(autoChk, el('span', '', 'auto_approve'));

     const liveSt = text(bot.status || (bot.enabled ? 'pending' : 'stopped')).toLowerCase();
     const pillCls = (liveSt === 'online' || liveSt === 'running') ? ' is-online' : (liveSt === 'error' ? ' is-error' : '');
     const pill = el('span', 'hcli-status-pill' + pillCls, liveSt);

     const rmBtn = el('button', 'gs-skip-btn', '✕');
     rmBtn.type = 'button';
     rmBtn.setAttribute('aria-label', t(botDisplayName + ' 삭제', 'Remove ' + botDisplayName));
     rmBtn.addEventListener('click', () => {
      hostCliDraftBots.splice(idx, 1);
      renderHostCliManagerDialog(false);
     });

     const nameCol = el('div', 'group');
     nameCol.append(nameInp, cliSel);
     row.append(nameCol, enabledLbl, cwdInp, autoLbl, pill, rmBtn);
     botListEl.append(row);
    });
   }
  }
 }

 function renderHostCliManagerIfOpen() {
  const dlg = $('hostCliManagerDialog');
  if (!dlg || !dlg.open || !hostCliHostId) return;
  const active = document.activeElement;
  if (active && dlg.contains(active) && (active.tagName === 'INPUT' || active.tagName === 'SELECT')) return;
  renderHostCliManagerDialog(false);
 }

 function openHostCliManagerDialog(hostId, triggerEl = null) {
  const dlg = $('hostCliManagerDialog');
  if (!dlg || !hostId) return;
  hostCliHostId = text(hostId);
  hostCliReturnFocus = triggerEl || document.activeElement;
  hostCliSuppressRestore = false;
  status('hostCliStatus', '');
  renderHostCliManagerDialog(true);
  if (!dlg.open) dlg.showModal();
  if ($('hostCliCloseBtn')) $('hostCliCloseBtn').focus();
 }

 function closeHostCliManagerDialog(restoreFocus = true) {
  const dlg = $('hostCliManagerDialog');
  hostCliSuppressRestore = !restoreFocus;
  if (dlg && dlg.open) dlg.close();
 }

 if ($('hostPopoverCliBtn')) {
  $('hostPopoverCliBtn').addEventListener('click', () => {
   const id = hostPopoverState.hostId;
   closeHostPopover(false);
   if (id) openHostCliManagerDialog(id, $('hostPopoverCliBtn'));
  });
 }
 if ($('hostCliAddManualBtn')) {
  $('hostCliAddManualBtn').addEventListener('click', () => {
   const nextAlias = 'cli-bot-' + (hostCliDraftBots.length + 1);
   hostCliDraftBots.push({
    agent_id: '',
    alias: nextAlias,
    name: nextAlias,
    cli: 'claude',
    enabled: true,
    cwd: '',
    auto_approve: false,
    status: 'pending',
   });
   renderHostCliManagerDialog(false);
  });
 }
 if ($('hostCliSaveBtn')) {
  $('hostCliSaveBtn').addEventListener('click', async () => {
   if (!hostCliHostId) return;
   const btn = $('hostCliSaveBtn');
   btn.disabled = true;
   status('hostCliStatus', t('CLI 데몬 설정 저장 중…', 'Saving CLI daemon config…'), '');
   try {
    const payload = buildHostCliBotsPayload(hostCliDraftBots);
    await api('/api/hosts/' + encodeURIComponent(hostCliHostId) + '/cli-bots', {
     method: 'POST',
     body: JSON.stringify(payload),
    });
    status('hostCliStatus', t('✅ CLI 데몬 설정이 저장·적용되었습니다.', '✅ CLI daemon config saved and applied.'), 'success');
    showToast(t('🖥️ CLI 데몬 설정 저장 완료 (' + payload.bots.length + '개)', '🖥️ Saved CLI daemon config (' + payload.bots.length + ' bots)'), 'success');
    await refresh();
    renderHostCliManagerDialog(true);
   } catch (err) {
    const msg = (err && err.message) ? err.message : t('호스트 CLI 설정 저장 실패', 'Failed to save host CLI config');
    status('hostCliStatus', '⚠️ ' + msg, 'error');
    showToast(t('CLI 데몬 저장 실패: ' + msg, 'CLI daemon save failed: ' + msg), 'warn');
   } finally {
    btn.disabled = false;
   }
  });
 }
 if ($('hostCliCloseBtn')) $('hostCliCloseBtn').addEventListener('click', () => closeHostCliManagerDialog(true));
 if ($('hostCliCancelBtn')) $('hostCliCancelBtn').addEventListener('click', () => closeHostCliManagerDialog(true));
 if ($('hostCliManagerDialog')) {
  $('hostCliManagerDialog').addEventListener('click', ev => { if (ev.target === $('hostCliManagerDialog')) closeHostCliManagerDialog(true); });
  $('hostCliManagerDialog').addEventListener('cancel', ev => { ev.preventDefault(); closeHostCliManagerDialog(true); });
  $('hostCliManagerDialog').addEventListener('close', () => {
   const prev = hostCliReturnFocus;
   const suppress = hostCliSuppressRestore;
   hostCliReturnFocus = null;
   hostCliSuppressRestore = false;
   if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
    requestAnimationFrame(() => { try { prev.focus(); } catch {} });
   }
  });
 }

 // --- Bot Character Avatar Living SVG Slime Engine & Picker Dialog (#botAvatarDialog) ---
 let slimeSvgUid = 0;

 function nextSlimeSvgUid() {
  slimeSvgUid += 1;
  return slimeSvgUid;
 }

 function getBotAvatarPalette(colorId) {
  const entry = BOT_AVATAR_COLORS.find(c => c.id === colorId) || BOT_AVATAR_COLORS[BOT_AVATAR_COLORS.length - 1];
  const isLight = theme === 'light';
  return {
   bg: isLight ? entry.lightBg : entry.darkBg,
   fg: isLight ? entry.lightFg : entry.darkFg,
   ring: isLight ? entry.lightRing : entry.darkRing,
   slime: entry.slime || getSlimePalette(colorId),
  };
 }

 function appendSlimeEyes(eyeGroup, eyeStyle, slimeState) {
  if (slimeState === 'offline') {
   const sleepyAttrs = { fill: 'none', stroke: SLIME_EYE_INK, 'stroke-width': '5.2', 'stroke-linecap': 'round', opacity: '0.82' };
   eyeGroup.append(
    svg('path', Object.assign({ d: 'M27,54 Q34.5,61 42,54' }, sleepyAttrs)),
    svg('path', Object.assign({ d: 'M58,54 Q65.5,61 73,54' }, sleepyAttrs)),
   );
   return;
  }
  const filledAttrs = { fill: SLIME_EYE_INK, stroke: SLIME_EYE_SOFT, 'stroke-width': '1.2', 'stroke-opacity': '0.45', 'stroke-linejoin': 'round' };
  const strokeAttrs = width => ({ fill: 'none', stroke: SLIME_EYE_INK, 'stroke-width': String(width), 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
  switch (eyeStyle) {
   case 'scribble': {
    const leftD = 'M25.5,43.5 L35.5,38.5 L24,49.5 L40,40.5 L25,56 L42.5,45.5 L28.5,60.5 L43,52 L35,61.5';
    const rightD = 'M57.5,43.5 L67.5,38.5 L56,49.5 L72,40.5 L57,56 L74.5,45.5 L60.5,60.5 L75,52 L67,61.5';
    const soft = { fill: 'none', stroke: SLIME_EYE_SOFT, 'stroke-width': '6.2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', opacity: '0.55' };
    const core = strokeAttrs('4.6');
    eyeGroup.append(
     svg('path', Object.assign({ d: leftD }, soft)),
     svg('path', Object.assign({ d: rightD }, soft)),
     svg('path', Object.assign({ d: leftD }, core)),
     svg('path', Object.assign({ d: rightD }, core)),
    );
    return;
   }
   case 'grok_slant': {
    const gAttrs = { fill: SLIME_EYE_INK, stroke: SLIME_EYE_SOFT, 'stroke-width': '1.6', 'stroke-opacity': '0.55', 'stroke-linejoin': 'round' };
    eyeGroup.append(
     svg('path', Object.assign({ d: 'M25,45 C29,42 39,45 43,51 C44,55 39,59 33,58 C27,57 23,50 25,45 Z' }, gAttrs)),
     svg('path', Object.assign({ d: 'M75,45 C71,42 61,45 57,51 C56,55 61,59 67,58 C73,57 77,50 75,45 Z' }, gAttrs)),
    );
    return;
   }
   case 'brush_calm': {
    const bAttrs = strokeAttrs('5.4');
    eyeGroup.append(
     svg('path', Object.assign({ d: 'M26,52 C29,43 39,42 42,51 C38,48 31,49 28,54' }, bAttrs)),
     svg('path', Object.assign({ d: 'M58,51 C61,42 71,43 74,52 C70,49 63,48 60,54' }, bAttrs)),
    );
    return;
   }
   case 'soft_oval':
    eyeGroup.append(
     svg('ellipse', Object.assign({ cx: '34.5', cy: '50', rx: '7.2', ry: '9.5', transform: 'rotate(-7 34.5 50)' }, filledAttrs)),
     svg('ellipse', Object.assign({ cx: '65.5', cy: '50', rx: '7.2', ry: '9.5', transform: 'rotate(7 65.5 50)' }, filledAttrs)),
    );
    return;
   case 'pill_focus':
    eyeGroup.append(
     svg('rect', Object.assign({ x: '26.5', y: '43', width: '15', height: '12', rx: '6' }, filledAttrs)),
     svg('rect', Object.assign({ x: '58.5', y: '43', width: '15', height: '12', rx: '6' }, filledAttrs)),
    );
    return;
   case 'twin_scribble': {
    const tAttrs = strokeAttrs('5.0');
    eyeGroup.append(
     svg('path', Object.assign({ d: 'M26,47 L37,43 L27,53 L40,49 L30,58 L41,55' }, tAttrs)),
     svg('path', Object.assign({ d: 'M59,47 L70,43 L60,53 L73,49 L63,58 L74,55' }, tAttrs)),
    );
    return;
   }
   case 'swift':
    eyeGroup.append(
     svg('ellipse', Object.assign({ cx: '35.5', cy: '53', rx: '8.2', ry: '5.6', transform: 'rotate(14 35.5 53)' }, filledAttrs)),
     svg('ellipse', Object.assign({ cx: '64.5', cy: '53', rx: '8.2', ry: '5.6', transform: 'rotate(-14 64.5 53)' }, filledAttrs)),
    );
    return;
   case 'zen_round':
    eyeGroup.append(
     svg('circle', Object.assign({ cx: '35', cy: '52', r: '7.8' }, filledAttrs)),
     svg('circle', Object.assign({ cx: '65', cy: '52', r: '7.8' }, filledAttrs)),
    );
    return;
   case 'cheeky':
    eyeGroup.append(
     svg('path', Object.assign({ d: 'M26,45 L38,41 L27,52 L40,48 L30,58 L39,55' }, strokeAttrs('5.0'))),
     svg('path', Object.assign({ d: 'M58,52 Q66,44 74,52' }, strokeAttrs('5.8'))),
    );
    return;
   case 'tall_oval':
    eyeGroup.append(
     svg('rect', Object.assign({ x: '29', y: '40', width: '11.5', height: '19.5', rx: '5.75' }, filledAttrs)),
     svg('rect', Object.assign({ x: '59.5', y: '40', width: '11.5', height: '19.5', rx: '5.75' }, filledAttrs)),
    );
    return;
   case 'scan':
    eyeGroup.append(
     svg('circle', Object.assign({ cx: '37', cy: '49', r: '8.4' }, filledAttrs)),
     svg('ellipse', Object.assign({ cx: '67', cy: '49', rx: '6.2', ry: '8.4' }, filledAttrs)),
    );
    return;
   case 'spark_brush': {
    const sAttrs = { fill: SLIME_EYE_INK, stroke: SLIME_EYE_SOFT, 'stroke-width': '1.4', 'stroke-opacity': '0.55', 'stroke-linejoin': 'round' };
    eyeGroup.append(
     svg('path', Object.assign({ d: 'M35,41 C38,47 41,50 43,51 C38,53 36,56 35,60 C34,56 31,53 27,51 C31,50 34,47 35,41 Z' }, sAttrs)),
     svg('path', Object.assign({ d: 'M65,41 C68,47 71,50 73,51 C68,53 66,56 65,60 C64,56 61,53 57,51 C61,50 64,47 65,41 Z' }, sAttrs)),
    );
    return;
   }
   case 'steady_bar':
    eyeGroup.append(
     svg('rect', Object.assign({ x: '25.5', y: '44', width: '17', height: '9.5', rx: '4.75' }, filledAttrs)),
     svg('rect', Object.assign({ x: '57.5', y: '44', width: '17', height: '9.5', rx: '4.75' }, filledAttrs)),
    );
    return;
   case 'happy_arc': {
    const hAttrs = strokeAttrs('5.8');
    eyeGroup.append(
     svg('path', Object.assign({ d: 'M27,53 Q34.5,42 42,53' }, hAttrs)),
     svg('path', Object.assign({ d: 'M58,53 Q65.5,42 73,53' }, hAttrs)),
    );
    return;
   }
   default:
    eyeGroup.append(
     svg('circle', Object.assign({ cx: '35', cy: '51', r: '7.4' }, filledAttrs)),
     svg('circle', Object.assign({ cx: '65', cy: '51', r: '7.4' }, filledAttrs)),
    );
  }
 }

 function buildSlimeSvgParts(defsTarget, charId, colorId, slimeState, shapeId = 'squircle') {
  const uid = nextSlimeSvgUid();
  const charSpec = getSlimeShape(charId);
  const bodyShape = getSlimeBodyShape(shapeId);
  const pal = getSlimePalette(colorId);
  const gId = 'slime-g-' + uid;
  const rimId = 'slime-rim-' + uid;
  const hiId = 'slime-hi-' + uid;
  const clipId = 'slime-clip-' + uid;

  const bodyGrad = svg('radialGradient', { id: gId, cx: '36%', cy: '28%', r: '72%', fx: '30%', fy: '22%' });
  bodyGrad.append(
   svg('stop', { offset: '0%', 'stop-color': pal.top }),
   svg('stop', { offset: '52%', 'stop-color': pal.mid }),
   svg('stop', { offset: '88%', 'stop-color': pal.deep }),
   svg('stop', { offset: '100%', 'stop-color': pal.rim }),
  );

  const rimGrad = svg('linearGradient', { id: rimId, x1: '14%', y1: '8%', x2: '86%', y2: '92%' });
  rimGrad.append(
   svg('stop', { offset: '0%', 'stop-color': pal.glow, 'stop-opacity': '0.68' }),
   svg('stop', { offset: '45%', 'stop-color': pal.glow, 'stop-opacity': '0.08' }),
   svg('stop', { offset: '100%', 'stop-color': pal.deep, 'stop-opacity': '0.45' }),
  );

  const hiGrad = svg('radialGradient', { id: hiId, cx: '50%', cy: '50%', r: '50%' });
  hiGrad.append(
   svg('stop', { offset: '0%', 'stop-color': pal.glow, 'stop-opacity': '0.72' }),
   svg('stop', { offset: '60%', 'stop-color': pal.glow, 'stop-opacity': '0.22' }),
   svg('stop', { offset: '100%', 'stop-color': pal.glow, 'stop-opacity': '0' }),
  );

  const clipPath = svg('clipPath', { id: clipId });
  clipPath.append(svg('path', { d: bodyShape.d }));

  defsTarget.append(bodyGrad, rimGrad, hiGrad, clipPath);

  const bodyGroup = svg('g', { class: 'slime-body' });
  bodyGroup.append(svg('path', { class: 'slime-body-path', d: bodyShape.d, fill: 'url(#' + gId + ')' }));

  const hi = bodyShape.hi;
  const innerShade = svg('g', { 'clip-path': 'url(#' + clipId + ')' });
  innerShade.append(
   svg('ellipse', { cx: '68', cy: '76', rx: '44', ry: '26', transform: 'rotate(-22 68 76)', fill: pal.deep, opacity: '0.22' }),
   svg('ellipse', { cx: String(hi[0]), cy: String(hi[1]), rx: String(hi[2]), ry: String(hi[3]), transform: 'rotate(' + hi[4] + ' ' + hi[0] + ' ' + hi[1] + ')', fill: 'url(#' + hiId + ')' }),
   svg('path', { d: bodyShape.d, fill: 'none', stroke: 'url(#' + rimId + ')', 'stroke-width': '5.5' }),
  );
  bodyGroup.append(
   innerShade,
   svg('path', { d: bodyShape.d, fill: 'none', stroke: pal.rim, 'stroke-opacity': '0.32', 'stroke-width': '1' }),
  );

  const eyeGroup = svg('g', { class: 'slime-eyes' });
  appendSlimeEyes(eyeGroup, charSpec.eye, slimeState);
  bodyGroup.append(eyeGroup);
  return bodyGroup;
 }

 function createSlimeSvgEl(charId, colorId, slimeState = 'online', seed = '', shapeId = 'squircle') {
  const normChar = typeof stripBotAvatarV2Prefix === 'function' ? stripBotAvatarV2Prefix(charId) : String(charId || '').trim().toLowerCase();
  const normShape = String(shapeId || '').trim().toLowerCase();
  const normColor = String(colorId || '').trim().toLowerCase();
  const safeChar = BOT_AVATAR_CHARACTER_IDS.has(normChar) ? normChar : 'openbot';
  const safeShape = BOT_AVATAR_SHAPE_IDS.has(normShape) ? normShape : 'squircle';
  const safeColor = BOT_AVATAR_COLOR_IDS.has(normColor) ? normColor : 'slate';
  const safeState = (slimeState === 'busy' || slimeState === 'offline') ? slimeState : 'online';
  const svgEl = svg('svg', {
   class: 'slime-svg',
   viewBox: '0 0 100 100',
   'aria-hidden': 'true',
   focusable: 'false',
   'data-slime-char': safeChar,
   'data-slime-shape': safeShape,
   'data-slime-color': safeColor,
   'data-slime-state': safeState,
  });
  svgEl.style.setProperty('--slime-delay', slimeDelayForSeed(seed || (safeChar + ':' + safeShape + ':' + safeColor)));
  const defs = svg('defs');
  const bodyGroup = buildSlimeSvgParts(defs, safeChar, safeColor, safeState, safeShape);
  svgEl.append(defs, bodyGroup);
  return svgEl;
 }

 function createBotSlimeSvg(avatar, opts = {}) {
  const av = avatar && typeof avatar === 'object' ? avatar : {};
  const o = opts && typeof opts === 'object' ? opts : {};
  const charId = av.character || o.character || 'openbot';
  const shapeId = av.shape || o.shape || 'squircle';
  const colorId = av.color || o.color || 'slate';
  const slimeState = o.state || av.state || 'online';
  const seed = o.seed || av.seed || (charId + ':' + shapeId + ':' + colorId);
  return createSlimeSvgEl(charId, colorId, slimeState, seed, shapeId);
 }

 function renderTopologySlime(defsTarget, charId, colorId, slimeState = 'online', seed = '', opts = {}) {
  const normChar = typeof stripBotAvatarV2Prefix === 'function' ? stripBotAvatarV2Prefix(charId) : String(charId || '').trim().toLowerCase();
  const normColor = String(colorId || '').trim().toLowerCase();
  const normShape = opts && typeof opts.shape === 'string' ? opts.shape.trim().toLowerCase() : '';
  const safeChar = BOT_AVATAR_CHARACTER_IDS.has(normChar) ? normChar : 'openbot';
  const safeShape = BOT_AVATAR_SHAPE_IDS.has(normShape) ? normShape : 'squircle';
  const safeColor = BOT_AVATAR_COLOR_IDS.has(normColor) ? normColor : 'slate';
  const safeState = (slimeState === 'busy' || slimeState === 'offline') ? slimeState : 'online';
  const x = -72;
  const y = -16;
  const sc = 0.32;
  const host = svg('g', {
   class: 'slime-svg topo-slime',
   transform: 'translate(' + x + ' ' + y + ') scale(' + sc + ')',
   'data-slime-char': safeChar,
   'data-slime-shape': safeShape,
   'data-slime-color': safeColor,
   'data-slime-state': safeState,
  });
  host.style.setProperty('--slime-delay', slimeDelayForSeed(seed || (safeChar + ':' + safeShape + ':' + safeColor)));
  let defsBox = defsTarget;
  if (!defsBox) {
   defsBox = svg('defs');
   host.append(defsBox);
  }
  const bodyGroup = buildSlimeSvgParts(defsBox, safeChar, safeColor, safeState, safeShape);
  host.append(bodyGroup);
  return host;
 }

 function syncKtmRoomAvatarBtn(directPeer, isRenamingThis) {
  const roomAvBtn = $('ktmRoomAvatarBtn');
  if (!roomAvBtn) return;
  const showRoomAv = !!(directPeer && !isHuman(directPeer) && !isRenamingThis);
  roomAvBtn.hidden = !showRoomAv;
  if (showRoomAv) {
   const hdrResolved = resolveBotAvatar(directPeer);
   const hdrState = resolveLivePeerSlimeState(directPeer);
   const hdrSig = hdrResolved ? (directPeer.id + ':' + hdrResolved.character + ':' + hdrResolved.shape + ':' + hdrResolved.color + ':' + hdrState) : '';
   if (roomAvBtn.dataset.avatarSig !== hdrSig) {
    roomAvBtn.dataset.avatarSig = hdrSig;
    roomAvBtn.replaceChildren();
    const hdrAv = createBotAvatarEl(directPeer, 'sm', { resolved: hdrResolved, state: hdrState });
    if (hdrAv) roomAvBtn.append(hdrAv);
   }
   roomAvBtn.dataset.peerId = directPeer.id;
   const lbl = t(peerLabel(directPeer) + ' 아바타 변경', 'Customize ' + peerLabel(directPeer) + ' avatar');
   roomAvBtn.setAttribute('aria-label', lbl);
   roomAvBtn.title = lbl;
  } else {
   roomAvBtn.dataset.peerId = '';
   roomAvBtn.dataset.avatarSig = '';
  }
 }

 function resolveLivePeerSlimeState(peer, opts = {}) {
  const o = opts && typeof opts === 'object' ? opts : {};
  if (typeof o.state === 'string' && (o.state === 'online' || o.state === 'busy' || o.state === 'offline')) {
   return o.state;
  }
  const base = resolvePeerSlimeState(peer, o);
  if (base === 'online' && peer && typeof peerActivity === 'function') {
   const pa = peerActivity(peer);
   if (pa && (pa.state === 'working' || pa.state === 'waiting')) return 'busy';
  }
  return base;
 }

 // HubBot Concept A portrait (tight-fill crop of the master artwork). Rendered as a
 // DOM-safe <img> everywhere HubBot appears without an explicit custom character
 // override; falls back to the vector slime when the PNG fails to load.
 const HUBBOT_CONCEPT_A_AVATAR_SRC = '/assets/bot-avatars/hubbot-a.png?v=2';
 function hubBotPrefersConceptAImage(peer, resolved) {
  const isHub = typeof isHubBot === 'function' ? isHubBot(peer) : !!(peer && (peer.id === 'hubbot' || peer.isHubBot || peer.kind === 'hubbot'));
  if (!isHub) return false;
  const raw = String((peer && peer.avatar_character) || '').trim().toLowerCase();
  if (!raw || raw === 'hubbot' || raw === 'spark') return true;
  return !(resolved && resolved.explicitCharacter);
 }
 function createHubBotConceptAImg(resolved, slimeState, seed) {
  const img = document.createElement('img');
  img.src = HUBBOT_CONCEPT_A_AVATAR_SRC;
  img.className = 'bot-avatar-img';
  img.alt = 'HubBot';
  img.decoding = 'async';
  img.referrerPolicy = 'no-referrer';
  img.addEventListener('error', () => {
   if (!img.isConnected) return;
   img.replaceWith(createBotSlimeSvg(resolved, { state: slimeState, seed }));
  });
  return img;
 }
 function renderHubBotTopologyConceptA(defsTarget) {
  const clipId = 'hubbotConceptAClip';
  let defsBox = defsTarget;
  if (!defsBox) {
   defsBox = svg('defs');
  }
  if (!defsBox.querySelector('#' + clipId)) {
   const clip = svg('clipPath', { id: clipId });
   clip.append(svg('circle', { cx: '-58', cy: '-2', r: '19' }));
   defsBox.append(clip);
  }
  const g = svg('g', { 'clip-path': 'url(#' + clipId + ')' });
  if (defsBox !== defsTarget) g.append(defsBox);
  const img = svg('image', {
   href: HUBBOT_CONCEPT_A_AVATAR_SRC,
   x: '-77',
   y: '-21',
   width: '38',
   height: '38',
   preserveAspectRatio: 'xMidYMid slice',
  });
  g.append(img);
  return g;
 }
 function createBotAvatarEl(peer, size = 'md', opts = {}) {
  const resolved = (opts && opts.resolved) || resolveBotAvatar(peer);
  if (!resolved) return null;
  const sz = ['xs', 'sm', 'md', 'lg', 'xl'].includes(size) ? size : 'md';
  const slimeState = resolveLivePeerSlimeState(peer, opts);
  const wrap = el('span', 'bot-av bot-avatar-badge bot-av--' + sz + ' bot-av--shape-' + resolved.shape + ' shape-' + resolved.shape + ' bot-av--color-' + resolved.color + (opts && opts.pop ? ' slime-pop' : ''));
  wrap.dataset.botAvatarChar = resolved.character;
  wrap.dataset.botAvatarShape = resolved.shape;
  wrap.dataset.avatarShape = resolved.shape;
  wrap.dataset.botAvatarColor = resolved.color;
  wrap.dataset.slimeState = slimeState;
  const seed = (peer && (peer.id || peer.alias)) || resolved.character;
  if (hubBotPrefersConceptAImage(peer, resolved)) {
   wrap.classList.add('bot-av--concept-a');
   wrap.append(createHubBotConceptAImg(resolved, slimeState, seed));
   return wrap;
  }
  const v2Plan = typeof resolveBotAvatarV2RenderPlan === 'function'
   ? resolveBotAvatarV2RenderPlan(peer, resolved, opts)
   : null;
  if (v2Plan && typeof createBotAvatarV2Node === 'function') {
   const useFull = typeof botAvatarV2UsesFullVariant === 'function' ? botAvatarV2UsesFullVariant(sz, opts) : (sz === 'xl');
   wrap.classList.add('bot-av--v2', useFull ? 'bot-av--v2-full' : 'bot-av--v2-face');
   if (v2Plan.isOptIn) wrap.classList.add('bot-av--v2-optin');
   wrap.dataset.botAvatarV2 = useFull ? 'full' : 'face';
   wrap.append(createBotAvatarV2Node(peer, resolved, sz, slimeState, seed, Object.assign({}, opts, { v2Plan })));
   return wrap;
  }
  const inner = el('span', 'bot-av-inner');
  const slimeSvg = createBotSlimeSvg(resolved, { state: slimeState, seed });
  inner.append(slimeSvg);
  wrap.append(inner);
  return wrap;
 }

 let botAvPeerId = '';
 let botAvDraft = { character: '', shape: '', color: '' };
 let botAvPreviewState = 'online';
 let botAvReturnFocus = null;
 let botAvSuppressRestore = false;
 let botAvSaving = false;

 function botAvCharLabel(id) {
  if (typeof BOT_AVATAR_V2_OPTIN_CHARACTERS !== 'undefined') {
   const v2 = BOT_AVATAR_V2_OPTIN_CHARACTERS.find(x => x.id === id);
   if (v2) return t(v2.nameKo, v2.nameEn);
  }
  const c = BOT_AVATAR_CHARACTERS.find(x => x.id === id);
  return c ? t(c.nameKo, c.nameEn) : id;
 }
 function botAvShapeLabel(id) {
  const s = BOT_AVATAR_SHAPES.find(x => x.id === id);
  return s ? t(s.nameKo, s.nameEn) : id;
 }
 function botAvColorLabel(id) {
  const c = BOT_AVATAR_COLORS.find(x => x.id === id);
  return c ? t(c.nameKo, c.nameEn) : id;
 }

 function syncBotAvMotionButtons() {
  const pills = [
   ['botAvMotionOnline', 'online'],
   ['botAvMotionBusy', 'busy'],
   ['botAvMotionOffline', 'offline'],
  ];
  for (const [btnId, mode] of pills) {
   const btn = $(btnId);
   if (btn) btn.setAttribute('aria-pressed', String(botAvPreviewState === mode));
  }
 }

 function renderBotAvatarDialog(triggerPop = false, restoreSelector = '') {
  const dlg = $('botAvatarDialog');
  if (!dlg || !botAvPeerId) return;
  const peer = peers().find(p => p.id === botAvPeerId);
  if (!peer) return;
  const draftPeer = Object.assign({}, peer, {
   avatar_character: botAvDraft.character,
   avatar_shape: botAvDraft.shape,
   avatar_color: botAvDraft.color,
  });
  const resolved = resolveBotAvatar(draftPeer);
  if (!resolved) return;

  syncBotAvMotionButtons();

  const activeShape = botAvDraft.shape || resolved.shape;
  const activeColor = botAvDraft.color || resolved.color;

  const previewSlot = $('botAvPreviewSlot');
  if (previewSlot) {
   previewSlot.replaceChildren();
   const bigAv = createBotAvatarEl(draftPeer, 'xl', { resolved, state: botAvPreviewState, pop: Boolean(triggerPop), full: true });
   if (bigAv) {
    bigAv.id = 'botAvatarPreview';
    previewSlot.append(bigAv);
   }
  }
  if ($('botAvPreviewName')) $('botAvPreviewName').textContent = peerLabel(peer);
  if ($('botAvPreviewMeta')) {
   const modeTag = !botAvDraft.character ? t('자동 (', 'Auto (') + botAvCharLabel(resolved.character) + ')' : botAvCharLabel(resolved.character);
   $('botAvPreviewMeta').textContent = botAvShapeLabel(resolved.shape) + ' · ' + modeTag + ' · ' + botAvColorLabel(resolved.color);
  }

  const shapeRow = $('botAvShapeRow');
  if (shapeRow) {
   shapeRow.replaceChildren();
   const shapePreviewChar = typeof stripBotAvatarV2Prefix === 'function' ? stripBotAvatarV2Prefix(resolved.character) : resolved.character;
   for (const sh of BOT_AVATAR_SHAPES) {
    const isSel = activeShape === sh.id;
    const btn = el('button', 'bot-av-shape-btn');
    btn.type = 'button';
    btn.dataset.avShape = sh.id;
    btn.setAttribute('aria-pressed', String(isSel));
    btn.setAttribute('aria-label', t(sh.nameKo + ' 모양 선택', 'Select ' + sh.nameEn + ' shape'));
    const shapeSlime = el('span', 'bot-av-shape-slime');
    shapeSlime.setAttribute('aria-hidden', 'true');
    shapeSlime.append(createBotSlimeSvg({ character: shapePreviewChar, shape: sh.id, color: activeColor }, { state: botAvPreviewState, seed: 'shape-btn:' + sh.id }));
    btn.append(shapeSlime, el('span', '', t(sh.nameKo, sh.nameEn)));
    btn.addEventListener('click', () => {
     botAvDraft.shape = sh.id;
     renderBotAvatarDialog(true, '[data-av-shape="' + sh.id + '"]');
    });
    shapeRow.append(btn);
   }
  }

  const charGrid = $('botAvCharGrid');
  if (charGrid) {
   charGrid.replaceChildren();
   const autoSelected = !botAvDraft.character;
   const autoPeer = Object.assign({}, peer, { avatar_character: '', avatar_shape: '', avatar_color: '' });
   const autoTile = el('button', 'bot-av-char-tile');
   autoTile.type = 'button';
   autoTile.dataset.avChar = '';
   autoTile.setAttribute('aria-pressed', String(autoSelected));
   autoTile.setAttribute('aria-label', t('자동 캐릭터 선택 (' + botAvCharLabel(resolved.autoCharacter) + ')', 'Auto character (' + botAvCharLabel(resolved.autoCharacter) + ')'));
   const autoAv = createBotAvatarEl(autoPeer, 'lg', {
    state: botAvPreviewState,
    full: true,
    hideRoleBadge: true,
   });
   if (autoAv) autoTile.append(autoAv);
   autoTile.append(el('span', 'bot-av-char-name', t('✨ 자동', '✨ Auto')));
   autoTile.addEventListener('click', () => {
    botAvDraft.character = '';
    renderBotAvatarDialog(true, '[data-av-char=""]');
   });
   charGrid.append(autoTile);

   if (typeof BOT_AVATAR_V2_OPTIN_CHARACTERS !== 'undefined') {
    for (const v2Ch of BOT_AVATAR_V2_OPTIN_CHARACTERS) {
     const isSel = botAvDraft.character === v2Ch.id;
     const tile = el('button', 'bot-av-char-tile bot-av-char-tile--v2');
     tile.type = 'button';
     tile.dataset.avChar = v2Ch.id;
     tile.setAttribute('aria-pressed', String(isSel));
     tile.setAttribute('aria-label', t(v2Ch.nameKo + ' 3D 캐릭터 선택', 'Select ' + v2Ch.nameEn + ' 3D character'));
     const tileWrap = el('span', 'bot-av-char-slime');
     tileWrap.setAttribute('aria-hidden', 'true');
     const v2TileAv = createBotAvatarEl(peer, 'lg', {
      resolved: Object.assign({}, resolved, {
       character: v2Ch.id,
       shape: activeShape,
       color: activeColor,
       isCustom: true,
       explicitCharacter: v2Ch.id,
      }),
      state: botAvPreviewState,
      full: true,
      hideRoleBadge: true,
     });
     if (v2TileAv) tileWrap.append(v2TileAv);
     tile.append(tileWrap, el('span', 'bot-av-char-name', t(v2Ch.nameKo, v2Ch.nameEn)));
     tile.addEventListener('click', () => {
      botAvDraft.character = v2Ch.id;
      renderBotAvatarDialog(true, '[data-av-char="' + v2Ch.id + '"]');
     });
     charGrid.append(tile);
    }
   }

   for (const ch of BOT_AVATAR_CHARACTERS) {
    const isSel = botAvDraft.character === ch.id;
    const tile = el('button', 'bot-av-char-tile');
    tile.type = 'button';
    tile.dataset.avChar = ch.id;
    tile.setAttribute('aria-pressed', String(isSel));
    tile.setAttribute('aria-label', t(ch.nameKo + ' 캐릭터 선택', 'Select ' + ch.nameEn + ' character'));
    const slimeWrap = el('span', 'bot-av-char-slime');
    slimeWrap.setAttribute('aria-hidden', 'true');
    slimeWrap.append(createBotSlimeSvg({ character: ch.id, shape: activeShape, color: activeColor }, { state: botAvPreviewState, seed: 'picker:' + ch.id }));
    tile.append(slimeWrap, el('span', 'bot-av-char-name', t(ch.nameKo, ch.nameEn)));
    tile.addEventListener('click', () => {
     botAvDraft.character = ch.id;
     renderBotAvatarDialog(true, '[data-av-char="' + ch.id + '"]');
    });
    charGrid.append(tile);
   }
  }

  const colorGrid = $('botAvColorGrid');
  if (colorGrid) {
   colorGrid.replaceChildren();
   const isLight = theme === 'light';
   for (const col of BOT_AVATAR_COLORS) {
    const isSel = activeColor === col.id;
    const btn = el('button', 'bot-av-color-btn');
    btn.type = 'button';
    btn.dataset.avColor = col.id;
    btn.setAttribute('aria-pressed', String(isSel));
    btn.setAttribute('aria-label', t(col.nameKo + ' 색상 조합 선택', 'Select ' + col.nameEn + ' color palette'));
    const dot = el('span', 'bot-av-swatch-dot');
    dot.setAttribute('aria-hidden', 'true');
    const sp = col.slime || getSlimePalette(col.id);
    dot.style.setProperty('--swatch-bg', isLight ? col.lightBg : col.darkBg);
    dot.style.setProperty('--swatch-ring', isLight ? col.lightRing : col.darkRing);
    dot.style.setProperty('--swatch-top', sp.top);
    dot.style.setProperty('--swatch-mid', sp.mid);
    dot.style.setProperty('--swatch-deep', sp.deep);
    dot.style.setProperty('--swatch-rim', sp.rim);
    btn.append(dot, el('span', '', t(col.nameKo, col.nameEn)));
    btn.addEventListener('click', () => {
     botAvDraft.color = col.id;
     renderBotAvatarDialog(true, '[data-av-color="' + col.id + '"]');
    });
    colorGrid.append(btn);
   }
  }

  if ($('botAvSaveBtn')) $('botAvSaveBtn').disabled = botAvSaving;
  if (restoreSelector) {
   const target = dlg.querySelector(restoreSelector);
   if (target && typeof target.focus === 'function') target.focus();
  }
 }

 function renderBotAvatarDialogIfOpen() {
  const dlg = $('botAvatarDialog');
  if (dlg && dlg.open && botAvPeerId) renderBotAvatarDialog(false);
 }

 function openBotAvatarDialog(peerId, triggerEl = null) {
  const dlg = $('botAvatarDialog');
  if (!dlg || !peerId) return;
  const peer = peers().find(p => p.id === peerId);
  if (!peer || isHuman(peer)) return;
  botAvPeerId = peer.id;
  const rawPeerChar = text(peer.avatar_character).trim().toLowerCase();
  botAvDraft = {
   character: isValidBotAvatarCharacterId(rawPeerChar) ? rawPeerChar : '',
   shape: BOT_AVATAR_SHAPE_IDS.has(text(peer.avatar_shape).trim().toLowerCase()) ? text(peer.avatar_shape).trim().toLowerCase() : '',
   color: BOT_AVATAR_COLOR_IDS.has(text(peer.avatar_color).trim().toLowerCase()) ? text(peer.avatar_color).trim().toLowerCase() : '',
  };
  botAvPreviewState = resolveLivePeerSlimeState(peer);
  botAvSaving = false;
  status('botAvStatus', '');
  botAvReturnFocus = triggerEl || document.activeElement;
  botAvSuppressRestore = false;
  renderBotAvatarDialog(false);
  if (!dlg.open) dlg.showModal();
  if ($('botAvCloseBtn')) $('botAvCloseBtn').focus();
 }

 function closeBotAvatarDialog(restoreFocus = true) {
  const dlg = $('botAvatarDialog');
  botAvSuppressRestore = !restoreFocus;
  if (dlg && dlg.open) dlg.close();
 }

 async function saveBotAvatarSelection() {
  if (!botAvPeerId || botAvSaving) return;
  const peerId = botAvPeerId;
  const payload = buildBotAvatarPayload(botAvDraft);
  const peerRef = peers().find(p => p.id === peerId);
  const prevAvatar = peerRef ? {
   avatar_character: peerRef.avatar_character || '',
   avatar_shape: peerRef.avatar_shape || '',
   avatar_color: peerRef.avatar_color || '',
  } : null;

  botAvSaving = true;
  if ($('botAvSaveBtn')) $('botAvSaveBtn').disabled = true;
  status('botAvStatus', t('아바타 저장 중…', 'Saving avatar…'), '');

  // Optimistic UI update across Peer Cards, Inspector, Messenger & Topology
  if (peerRef) {
   peerRef.avatar_character = payload.character;
   peerRef.avatar_shape = payload.shape;
   peerRef.avatar_color = payload.color;
   renderPeers();
   renderTopology();
   if (selected === peerId) refreshEditorLiveStatus();
   renderMessengerIfOpen();
  }

  try {
   const res = await api('/api/peers/' + encodeURIComponent(peerId) + '/avatar', {
    method: 'POST',
    body: JSON.stringify(payload),
   });
   if (peerRef && res && typeof res === 'object') {
    if (typeof res.avatar_character === 'string') peerRef.avatar_character = res.avatar_character;
    if (typeof res.avatar_shape === 'string') peerRef.avatar_shape = res.avatar_shape;
    if (typeof res.avatar_color === 'string') peerRef.avatar_color = res.avatar_color;
   }
   status('botAvStatus', t('✅ 아바타가 저장되었습니다.', '✅ Avatar saved.'), 'success');
   showToast(t('🎨 ' + (peerRef ? peerLabel(peerRef) : peerId) + ' 아바타가 저장되었습니다.', '🎨 Saved avatar for ' + (peerRef ? peerLabel(peerRef) : peerId) + '.'), 'success');
   closeBotAvatarDialog(true);
   await refresh();
  } catch (err) {
   if (peerRef && prevAvatar) {
    peerRef.avatar_character = prevAvatar.avatar_character;
    peerRef.avatar_shape = prevAvatar.avatar_shape;
    peerRef.avatar_color = prevAvatar.avatar_color;
    renderPeers();
    renderTopology();
    if (selected === peerId) refreshEditorLiveStatus();
    renderMessengerIfOpen();
   }
   const msg = (err && err.message) ? err.message : t('아바타 저장 실패', 'Failed to save avatar');
   status('botAvStatus', '⚠️ ' + msg, 'error');
   showToast(t('아바타 저장 실패: ' + msg, 'Avatar save failed: ' + msg), 'warn');
  } finally {
   botAvSaving = false;
   if ($('botAvSaveBtn')) $('botAvSaveBtn').disabled = false;
  }
 }

 if ($('inspectorAvatarBtn')) {
  $('inspectorAvatarBtn').addEventListener('click', () => {
   if (selected) openBotAvatarDialog(selected, $('inspectorAvatarBtn'));
  });
 }
 if ($('editorAvatarBtn')) {
  $('editorAvatarBtn').addEventListener('click', () => {
   if (selected) openBotAvatarDialog(selected, $('editorAvatarBtn'));
  });
 }
 if ($('ktmRoomAvatarBtn')) {
  $('ktmRoomAvatarBtn').addEventListener('click', ev => {
   ev.stopPropagation();
   const pid = $('ktmRoomAvatarBtn').dataset.peerId;
   if (pid) openBotAvatarDialog(pid, $('ktmRoomAvatarBtn'));
  });
 }
 if ($('botAvRandomBtn')) {
  $('botAvRandomBtn').addEventListener('click', () => {
   botAvDraft = pickRandomBotAvatar();
   renderBotAvatarDialog(true);
  });
 }
 if ($('botAvResetBtn')) {
  $('botAvResetBtn').addEventListener('click', () => {
   botAvDraft = { character: '', shape: '', color: '' };
   renderBotAvatarDialog(true);
  });
 }
 for (const [btnId, mode] of [['botAvMotionOnline', 'online'], ['botAvMotionBusy', 'busy'], ['botAvMotionOffline', 'offline']]) {
  const mBtn = $(btnId);
  if (mBtn) {
   mBtn.addEventListener('click', () => {
    botAvPreviewState = mode;
    renderBotAvatarDialog(false);
   });
  }
 }
 if ($('botAvSaveBtn')) {
  $('botAvSaveBtn').addEventListener('click', () => { void saveBotAvatarSelection(); });
 }
 if ($('botAvCloseBtn')) $('botAvCloseBtn').addEventListener('click', () => closeBotAvatarDialog(true));
 if ($('botAvCancelBtn')) $('botAvCancelBtn').addEventListener('click', () => closeBotAvatarDialog(true));
 if ($('botAvatarDialog')) {
  $('botAvatarDialog').addEventListener('click', ev => { if (ev.target === $('botAvatarDialog')) closeBotAvatarDialog(true); });
  $('botAvatarDialog').addEventListener('cancel', ev => { ev.preventDefault(); closeBotAvatarDialog(true); });
  $('botAvatarDialog').addEventListener('close', () => {
   const prev = botAvReturnFocus;
   const suppress = botAvSuppressRestore;
   botAvReturnFocus = null;
   botAvSuppressRestore = false;
   if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
    requestAnimationFrame(() => { try { prev.focus(); } catch {} });
   }
  });
 }

// --- Web Header Focus: Grouped More Tools Popover (#moreToolsBtn / #moreToolsMenu) ---
function resolveHeaderFocusAnchor(el) {
 const menu = $('moreToolsMenu');
 const trigger = $('moreToolsBtn');
 if (el && menu && trigger && el.closest && el.closest('#moreToolsMenu')) {
  return trigger;
 }
 return el;
}
function syncMoreToolsDot() {
 const dot = $('moreToolsDot');
 if (!dot) return;
 const updBadge = $('updateAppBadge');
 const actBadge = $('activityFeedBadge');
 const ceoBadge = $('ceoInboxBadge');
 const sharedBadge = $('sharedStatesBadge');
 const hasSharedStates = !!(sharedBadge && !sharedBadge.hidden && Number(sharedBadge.textContent || 0) > 0);
 const hasUpdate = !!(updBadge && !updBadge.hidden);
 const actNum = actBadge && !actBadge.hidden ? parseInt(actBadge.textContent || '0', 10) : 0;
 const hasActivity = !!(actBadge && !actBadge.hidden && (actNum > 0 || (actBadge.textContent || '').trim() !== '0'));
 const ceoText = ceoBadge ? (ceoBadge.textContent || '').trim() : '';
 const hasCeoInbox = !!(ceoBadge && !ceoBadge.hidden && (Number(ceoText || 0) > 0 || ceoText.length > 0));
 dot.hidden = !(hasUpdate || hasActivity || hasCeoInbox || hasSharedStates);
}
function openMoreToolsMenu() {
 const menu = $('moreToolsMenu');
 const btn = $('moreToolsBtn');
 if (!menu || !btn) return;
 menu.hidden = false;
 btn.setAttribute('aria-expanded', 'true');
 const chrome = document.querySelector('header.chrome');
 if (chrome) chrome.classList.add('more-tools-open');
 const firstBtn = [...menu.querySelectorAll('button:not([disabled])')].find(b => !b.hidden && b.offsetParent !== null);
 if (firstBtn && typeof firstBtn.focus === 'function') {
  requestAnimationFrame(() => { try { firstBtn.focus(); } catch {} });
 }
}
function closeMoreToolsMenu(restoreFocus = false) {
 const menu = $('moreToolsMenu');
 const btn = $('moreToolsBtn');
 if (!menu || !btn) return;
 const wasOpen = !menu.hidden;
 menu.hidden = true;
 btn.setAttribute('aria-expanded', 'false');
 const chrome = document.querySelector('header.chrome');
 if (chrome) chrome.classList.remove('more-tools-open');
 if (wasOpen && restoreFocus && typeof btn.focus === 'function') {
  requestAnimationFrame(() => { try { btn.focus(); } catch {} });
 }
}
function toggleMoreToolsMenu() {
 const menu = $('moreToolsMenu');
 if (!menu) return;
 if (menu.hidden) openMoreToolsMenu();
 else closeMoreToolsMenu(true);
}
const MORE_TOOLS_AUTOCLOSE_IDS = new Set([
 'todayOverviewBtn', 'activityFeedBtn', 'exportBriefingBtn', 'getStartedBtn', 'openCeoInboxBtn',
 'openSharedStatesBtn', 'openOnboardingBtn', 'replayTourMenuBtn', 'telephonyAppBtn', 'hubbotAppBtn', 'installAppBtn', 'updateAppBtn',
 'tokenButton', 'prefsExportBtn', 'prefsImportBtn',
]);
if ($('moreToolsBtn')) {
 $('moreToolsBtn').addEventListener('click', ev => {
  ev.stopPropagation();
  toggleMoreToolsMenu();
 });
}
if ($('moreToolsMenu')) {
 $('moreToolsMenu').addEventListener('click', ev => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button') : null;
  if (btn && btn.id && MORE_TOOLS_AUTOCLOSE_IDS.has(btn.id)) {
   closeMoreToolsMenu(false);
  }
 });
}
document.addEventListener('pointerdown', ev => {
 const menu = $('moreToolsMenu');
 const btn = $('moreToolsBtn');
 if (!menu || menu.hidden) return;
 if (!menu.contains(ev.target) && (!btn || !btn.contains(ev.target))) {
  closeMoreToolsMenu(false);
 }
});
document.addEventListener('keydown', ev => {
 if (ev.key !== 'Escape') return;
 if (document.querySelector('dialog[open]')) return;
 const menu = $('moreToolsMenu');
 if (menu && !menu.hidden) {
  ev.preventDefault();
  ev.stopPropagation();
  closeMoreToolsMenu(true);
 }
});
syncMoreToolsDot();

// --- Web Progressive Disclosure: Simple / Advanced uiMode & Contextual Pending Pill ---
const UI_MODE_STORAGE_KEY = 'peers_bridge.uiMode';
function getUiMode() {
 try {
  if (typeof localStorage !== 'undefined' && localStorage) {
   const saved = localStorage.getItem(UI_MODE_STORAGE_KEY);
   if (saved === 'advanced' || saved === 'simple') return saved;
  }
 } catch {}
 try {
  const ds = document && document.documentElement && document.documentElement.dataset && document.documentElement.dataset.uiMode;
  if (ds === 'advanced' || ds === 'simple') return ds;
 } catch {}
 return 'simple';
}
var simplePendingCanonicalState = { count: null };
function setSimplePendingCanonicalCount(nextCount) {
 if (nextCount === null || nextCount === undefined) {
  simplePendingCanonicalState.count = null;
 } else if (typeof nextCount === 'number' && Number.isFinite(nextCount)) {
  simplePendingCanonicalState.count = Math.max(0, Math.floor(nextCount));
 }
 syncSimplePendingPill();
 // Keep mirrored #ceoInboxBadge / #moreToolsDot / mobile menu / switcher 1:1 with canonical CEO decisions SSOT (Issue #549)
 if (typeof simplePendingCanonicalState.count === 'number') {
  const canon = simplePendingCanonicalState.count;
  const badge = $('ceoInboxBadge');
  if (badge) {
   badge.hidden = canon === 0;
   badge.textContent = canon > 99 ? '99+' : String(canon);
   badge.title = canon > 0 ? t('지금 결정 필요 ' + canon + '건', canon + ' CEO decisions need attention') : '';
  }
  const btn = $('openCeoInboxBtn');
  if (btn) btn.setAttribute('aria-label', canon > 0 ? t('인박스 열기 (결정 필요 ' + canon + '건)', 'Open Inbox (' + canon + ' decisions needed)') : t('인박스 열기', 'Open Inbox'));
  if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
 }
}
function getSimplePendingCount(explicitCount) {
 if (typeof explicitCount === 'number' && Number.isFinite(explicitCount)) {
  return Math.max(0, Math.floor(explicitCount));
 }
 if (typeof simplePendingCanonicalState !== 'undefined' && simplePendingCanonicalState && typeof simplePendingCanonicalState.count === 'number' && Number.isFinite(simplePendingCanonicalState.count)) {
  return Math.max(0, Math.floor(simplePendingCanonicalState.count));
 }
 // Canonical CEO decisions SSOT (Issue #541): match `대표님이 지금 결정할 일` 1:1
 if (typeof ceoInboxState !== 'undefined' && ceoInboxState && ceoInboxState.data) {
  const rawCanon = ceoInboxState.data.canonical_ceo_total !== undefined
   ? ceoInboxState.data.canonical_ceo_total
   : (ceoInboxState.data.counts && ceoInboxState.data.counts.canonical_ceo_total);
  if (typeof rawCanon === 'number' && Number.isFinite(rawCanon)) {
   return Math.max(0, Math.floor(rawCanon));
  }
 }
 if (typeof displayed !== 'undefined' && displayed && typeof displayed.ceo_decisions_count === 'number' && Number.isFinite(displayed.ceo_decisions_count)) {
  return Math.max(0, Math.floor(displayed.ceo_decisions_count));
 }
 // Backward-compatible legacy fallback ONLY when canonical_ceo_total is absent
 const c = typeof ceoInboxState !== 'undefined' && ceoInboxState && ceoInboxState.data && ceoInboxState.data.counts
  ? ceoInboxState.data.counts
  : null;
 if (!c) return 0;
 const toNum = typeof num === 'function' ? num : (v => (Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0));
 return Math.max(0, Math.floor(toNum(c.decide) + toNum(c.unblock)));
}
function syncSimplePendingPill(explicitCount) {
 const pill = $('simplePendingPill');
 if (!pill) return;
 const count = getSimplePendingCount(explicitCount);
 const show = getUiMode() === 'simple' && count > 0;
 pill.dataset.count = String(count);
 pill.hidden = !show;
 const displayNum = count > 99 ? '99+' : String(count);
 const fullLbl = $('simplePendingPillLabel');
 if (fullLbl) fullLbl.textContent = t('결정 필요 ' + displayNum + '건', displayNum + ' decisions needed');
 const shortLbl = $('simplePendingPillShort');
 if (shortLbl) shortLbl.textContent = displayNum;
 const aria = count > 0
  ? t('지금 결정 필요 ' + count + '건 보기', 'View ' + count + ' decisions needed in Overview')
  : t('지금 결정 필요 보기', 'View decisions needed in Overview');
 pill.setAttribute('aria-label', aria);
 pill.title = aria;
}
function syncUiModeUi() {
 const mode = getUiMode();
 const adv = mode === 'advanced';
 try {
  if (document && document.documentElement && document.documentElement.dataset) {
   document.documentElement.dataset.uiMode = mode;
  }
 } catch {}
 const btn = $('uiModeToggleBtn');
 if (btn) {
  btn.setAttribute('aria-pressed', String(adv));
  const lblNode = btn.querySelector('.kub-lbl');
  if (lblNode) lblNode.textContent = adv ? t('고급 도구: 켬', 'Advanced tools: On') : t('고급 도구: 끔', 'Advanced tools: Off');
  const aria = adv
   ? t('고급 도구 켜짐 (클릭하여 기본 모드로 전환)', 'Advanced tools on (click to switch to Simple mode)')
   : t('고급 도구 끔 (클릭하여 고급 모드로 전환)', 'Advanced tools off (click to switch to Advanced mode)');
  btn.setAttribute('aria-label', aria);
  btn.title = aria;
 }
 syncSimplePendingPill();
 if (typeof renderSchedLedgerStrip === 'function') renderSchedLedgerStrip();
}
function setUiMode(mode, persist = true) {
 const next = mode === 'advanced' ? 'advanced' : 'simple';
 if (persist) {
  try {
   if (typeof localStorage !== 'undefined' && localStorage) {
    localStorage.setItem(UI_MODE_STORAGE_KEY, next);
   }
  } catch {}
 }
 try {
  if (document && document.documentElement && document.documentElement.dataset) {
   document.documentElement.dataset.uiMode = next;
  }
 } catch {}
 syncUiModeUi();
 return next;
}
if ($('uiModeToggleBtn')) {
 $('uiModeToggleBtn').addEventListener('click', () => {
  const next = setUiMode(getUiMode() === 'advanced' ? 'simple' : 'advanced', true);
  if (typeof showToast === 'function') {
   showToast(
    next === 'advanced'
     ? t('고급 도구를 켰습니다', 'Advanced tools enabled')
     : t('기본 모드로 전환했습니다', 'Switched to Simple mode'),
    'success'
   );
  }
 });
}
if ($('simplePendingPill')) {
 $('simplePendingPill').addEventListener('click', ev => {
  if (typeof jumpToOverviewDecisions === 'function') {
   jumpToOverviewDecisions(ev.currentTarget);
   return;
  }
  if (typeof openCeoInboxDrawer === 'function') openCeoInboxDrawer();
  else if ($('openCeoInboxBtn')) $('openCeoInboxBtn').click();
 });
}
syncUiModeUi();

