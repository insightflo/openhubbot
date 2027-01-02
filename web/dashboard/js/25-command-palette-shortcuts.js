// --- W1: Command Palette (Cmd+K / Ctrl+K) & Shortcut Cheatsheet (?) ---
let cmdPaletteActiveIdx = 0;
let cmdPaletteItems = [];
let cmdPalettePrevFocus = null;
let cmdPaletteSuppressFocusRestore = false;
let cmdPalettePendingConfirm = null;
let shortcutPrevFocus = null;
function closeMessengerIfOpenForNav() {
 const mDlg = $('messengerDialog');
 if (mDlg && mDlg.open) mDlg.close();
}
function getCommandPaletteContext() {
 const dlg = $('messengerDialog');
 let isBoardOpen = false, isScheduleOpen = false, roomId = '', selectedCount = 0;
 try { isBoardOpen = Boolean(boardOpen); } catch {}
 try { isScheduleOpen = Boolean(scheduleOpen); } catch {}
 try { roomId = activeRoomId || ''; } catch {}
 try { selectedCount = selectedTaskIds && typeof selectedTaskIds.size === 'number' ? selectedTaskIds.size : 0; } catch {}
 return {
  boardOpen: isBoardOpen,
  scheduleMode: isScheduleOpen,
  messengerOpen: Boolean(dlg && dlg.open),
  roomOpen: Boolean(dlg && dlg.open && roomId),
  activeRoomId: roomId,
  selectedTaskCount: selectedCount,
  hasSelection: selectedCount > 0,
 };
}
function commandPaletteRequiresMet(requires, ctx) {
 if (!requires || typeof requires !== 'object') return true;
 const state = ctx && typeof ctx === 'object' ? ctx : {};
 for (const key of ['boardOpen', 'roomOpen', 'hasSelection']) {
  if (requires[key] != null && Boolean(requires[key]) !== Boolean(state[key])) return false;
 }
 return true;
}
function filterCommandPaletteRegistryEntries(entries, ctx) {
 return (Array.isArray(entries) ? entries : []).filter(item => commandPaletteRequiresMet(item && item.requires, ctx));
}
function getCommandPaletteRegistry(ctx) {
 const items = [];
 const bots = botPeers();
 const allMsgs = messengerMessagePool();
 const roomIdx = buildRoomIndex(allMsgs);
 const pendingApprovals = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 // 1) Pending approvals: navigation-only; decisions are never submitted from the palette.
 for (const ap of pendingApprovals) {
  const reqId = text(ap.requester_id || ap.requester_peer_id || ap.from_id || '');
  const reqName = reqId ? displayName(reqId, ap.requester_alias) : text(ap.requester_alias || ap.requester_name || '');
  const targetRoom = resolveCanonicalApprovalRoomId(ap) || 'direct:hubbot';
  items.push({
   id: 'approval:' + text(ap.id),
   group: t('승인 대기', 'Pending Approvals'),
   kubIcon: 'clock',
   title: '#' + text(ap.id) + ' ' + clipText(text(ap.title || ap.summary || t('승인 요청', 'Approval request')), 56),
   subtitle: reqName ? (reqName + ' · ' + t('승인 요청 열기', 'Open approval room')) : t('승인 요청 열기', 'Open approval room'),
   meta: t('승인', 'Approval'),
   keywords: 'approval 승인 ' + reqName + ' ' + text(ap.summary),
   run: () => { openMessengerRoom(targetRoom); },
  });
 }
 // 2) Rooms & Direct Bots
 for (const grp of customRooms) {
  const cfg = roomConfig(grp.id);
  const unreadCnt = unreadForMe(roomRawMessages(cfg, roomIdx)).length;
  items.push({
   id: 'room:' + grp.id,
   group: t('대화방 · 봇', 'Rooms & Bots'),
   kubIcon: cfg.isTaskRoom ? 'board' : 'users',
   title: cfg.name,
   subtitle: cfg.members.map(id => displayName(id)).join(', ') || t('그룹 대화방', 'Group room'),
   meta: unreadCnt > 0 ? t(unreadCnt + ' 안읽음', unreadCnt + ' unread') : (cfg.isTaskRoom ? t('주제방', 'Topic room') : t('그룹', 'Group')),
   keywords: 'room group task ' + grp.id + ' ' + cfg.members.map(id => displayName(id)).join(' '),
   run: () => { openMessengerRoom(grp.id); },
  });
 }
 for (const bot of bots) {
  const rid = 'direct:' + bot.id;
  const cfg = roomConfig(rid);
  const unreadCnt = unreadForMe(roomRawMessages(cfg, roomIdx)).length;
  const act = peerActivity(bot);
  const isLive = online(bot);
  items.push({
   id: 'room:' + rid,
   group: t('대화방 · 봇', 'Rooms & Bots'),
   kubIcon: 'bot',
   title: peerLabel(bot),
   subtitle: text(bot.role || '') + (act.state === 'waiting' ? (' · ' + t('승인대기', 'Waiting')) : (act.state === 'working' ? (' · ' + t('작업중', 'Working')) : (isLive ? (' · ' + t('온라인', 'Online')) : (' · ' + t('오프라인', 'Offline'))))),
   meta: unreadCnt > 0 ? t(unreadCnt + ' 안읽음', unreadCnt + ' unread') : '1:1',
   keywords: 'bot direct dm peer ' + bot.id + ' ' + text(bot.alias) + ' ' + text(bot.role),
   run: () => { openMessengerRoom(rid); },
  });
 }
 // 3) Board tasks
 const taskKubIconMap = { queued: 'clock', in_progress: 'bolt', review: 'eye', done: 'check' };
 for (const tk of boardTasks()) {
  const assigneeNames = (Array.isArray(tk.assignees) ? tk.assignees : []).map(id => displayName(id)).join(', ');
  items.push({
   id: 'task:' + text(tk.id),
   group: t('업무 현황판', 'Board Tasks'),
   kubIcon: taskKubIconMap[tk.status] || 'board',
   title: '#' + text(tk.id) + ' ' + text(tk.title),
   subtitle: (assigneeNames ? assigneeNames + ' · ' : '') + taskStatusLabel(tk.status) + (tk.priority === 'high' ? (' · ' + t('긴급', 'High')) : ''),
   meta: tk.priority === 'high' ? t('긴급', 'HIGH') : taskStatusLabel(tk.status),
   keywords: 'task board 업무 ' + text(tk.description) + ' ' + assigneeNames,
   run: () => {
    closeMessengerIfOpenForNav();
    focusBoardTask(tk.id);
   },
  });
 }
 // 4) Quick Actions
 const quickActions = [
  {
   id: 'act:new-task',
   kubIcon: 'doc',
   title: t('새 업무 등록', 'New Task'),
   subtitle: t('업무 현황판에 새 업무 만들기', 'Create a new task on the Task Board'),
   keywords: 'new task create 업무 등록 추가',
   run: () => { closeMessengerIfOpenForNav(); setBoardMode(true); openTaskDialog(null); },
  },
  {
   id: 'act:new-group',
   kubIcon: 'users',
   title: t('새 그룹 대화방 만들기', 'New Group Room'),
   subtitle: t('여러 봇을 초대해 그룹 대화 시작', 'Invite multiple bots into a group chat'),
   keywords: 'new group room invite 그룹 초대 대화방',
   run: () => { openMessengerRoom(ctx.activeRoomId); showGroupEditor(null, []); },
  },
  {
   id: 'act:open-messenger',
   kubIcon: 'chat',
   title: t('대화방 열기', 'Open Messenger'),
   subtitle: t('읽지 않은 대화방 또는 최근 방 열기', 'Open unread or most recent chat room'),
   keywords: 'messenger chat open 대화방 메신저',
   run: () => { openMessengerRoom(firstUnreadRoomId() || ctx.activeRoomId); },
  },
  {
   id: 'act:switch-board',
   kubIcon: 'board',
   title: t('업무 현황판 보기', 'Switch to Task Board'),
   subtitle: t('칸반 업무 현황판으로 이동', 'Open Kanban Task Board view'),
   keywords: 'board kanban tasks 업무 현황판',
   run: () => { closeMessengerIfOpenForNav(); setBoardMode(true); },
  },
  {
   id: 'act:switch-schedule',
   kubIcon: 'calendar',
   title: t('봇 일정표', 'Bot Schedule'),
   subtitle: t('봇별 타임라인 일정표 열기/닫기', 'Toggle bot schedule timeline'),
   keywords: 'schedule calendar timeline 봇 일정표 스케줄 일정',
   run: () => { closeMessengerIfOpenForNav(); if (typeof setScheduleMode === 'function') setScheduleMode(!ctx.scheduleMode); },
  },
  {
   id: 'act:toggle-bot-panel',
   kubIcon: 'panel',
   title: t('봇 관리 패널', 'Bot Manager panel'),
   subtitle: t('활성 대화방 봇의 작업·예약·승인·원장 확인', 'Inspect the active room bot\'s work, schedules, approvals, and ledger'),
   keywords: 'bot inspector panel trace waterfall 봇 인스펙터 패널 작업 예약 승인 원장 트레이스',
   run: () => {
    if (!ctx.messengerOpen) openMessengerRoom(ctx.activeRoomId);
    if (typeof toggleKtmBotPanel === 'function') toggleKtmBotPanel();
   },
  },
  {
   id: 'act:switch-map',
   kubIcon: 'network',
   title: t('토폴로지 맵 보기', 'Switch to Topology Map'),
   subtitle: t('실시간 봇 네트워크 맵으로 돌아가기', 'Return to live bot topology map'),
   keywords: 'topology map network 토폴로지 맵 네트워크',
   run: () => { closeMessengerIfOpenForNav(); setBoardMode(false); if (typeof setScheduleMode === 'function' && ctx.scheduleMode) setScheduleMode(false); },
  },
  {
   id: 'act:toggle-theme',
   kubIcon: theme === 'light' ? 'moon' : 'sun',
   title: theme === 'light' ? t('다크 테마로 전환', 'Switch to Dark Theme') : t('라이트 테마로 전환', 'Switch to Light Theme'),
   subtitle: t('화면 색상 테마 전환', 'Toggle dark / light appearance'),
   keywords: 'theme dark light 테마 다크 라이트',
   run: () => {
    const btn = $('themeToggle');
    const r = btn ? btn.getBoundingClientRect() : { left: window.innerWidth / 2, top: 24, width: 0, height: 0 };
    revealThemeChange({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
   },
  },
  {
   id: 'act:toggle-ui-mode',
   kubIcon: 'swap',
   title: t('기본/고급 모드 전환', 'Switch Simple / Advanced mode'),
   subtitle: (typeof getUiMode === 'function' && getUiMode() === 'advanced')
    ? t('현재: 고급 도구 켜짐 → 기본 모드로 전환', 'Current: Advanced tools On → Switch to Simple mode')
    : t('현재: 기본 모드 → 고급 도구 켜기', 'Current: Simple mode → Enable Advanced tools'),
   keywords: 'simple advanced ui mode toggle 심플 고급 모드 도구 전환',
   run: () => {
    if (typeof setUiMode === 'function') {
     const next = setUiMode(getUiMode() === 'advanced' ? 'simple' : 'advanced', true);
     showToast(
      next === 'advanced'
       ? t('고급 도구를 켰습니다', 'Advanced tools enabled')
       : t('기본 모드로 전환했습니다', 'Switched to Simple mode'),
      'success'
     );
    }
   },
  },
  {
   id: 'act:connect-bot',
   kubIcon: 'plug',
   title: t('새 봇 연결', 'Connect Bot'),
   subtitle: t('앱봇 · 클라우드 봇 · MCP 봇 추가 등록', 'Register and connect a new bot'),
   keywords: 'connect bot register add 봇 연결 추가 등록',
   run: () => { closeMessengerIfOpenForNav(); openRegisterModal('service'); },
  },
  {
   id: 'act:refresh',
   kubIcon: 'refresh',
   title: t('새로고침', 'Refresh'),
   subtitle: t('최신 허브 스냅샷 즉시 다시 불러오기', 'Fetch latest hub snapshot now'),
   keywords: 'refresh reload sync 새로고침 동기화',
   run: () => { void refresh(); showToast(t('최신 상태로 새로고침했습니다', 'Refreshed latest snapshot'), 'success'); },
  },
  {
   id: 'act:global-search',
   kubIcon: 'search',
   title: t('전체 검색 열기', 'Open Global Search'),
   subtitle: t('모든 대화방 메시지, 업무, 봇을 한 번에 검색 (⌘⇧F)', 'Search messages, tasks, and bots across rooms (⌘⇧F)'),
   keywords: 'search global find message task bot 검색 전체',
   run: () => { if (typeof openGlobalSearch === 'function') openGlobalSearch(); },
  },
  {
   id: 'act:shortcuts',
   kubIcon: 'keyboard',
   title: t('키보드 단축키 보기', 'Keyboard Shortcuts'),
   subtitle: t('사용 가능한 키보드 단축키 안내 열기', 'Open keyboard shortcut cheatsheet'),
   keywords: 'shortcuts help keyboard 단축키 도움말',
   run: () => { openShortcutCheatsheet(); },
  },
  {
   id: 'act:toggle-board-density',
   kubIcon: 'list',
   title: boardDensity === 'compact' ? t('보드 밀도 편안하게', 'Comfortable Board Density') : t('보드 밀도 간결하게', 'Compact Board Density'),
   subtitle: t('현재 보드의 카드·행 간격 전환', 'Toggle card and row spacing on the current board'),
   keywords: 'board density compact comfortable 보드 밀도 간결 편안',
   requires: { boardOpen: true },
   run: () => { setBoardDensity(boardDensity === 'compact' ? 'comfortable' : 'compact'); },
  },
  {
   id: 'act:reset-board-filters',
   kubIcon: 'filter',
   title: t('빠른 필터 + 다중 필터 초기화', 'Reset Quick + Multi Filters'),
   subtitle: t('검색·긴급·미배정·완료 숨김·담당·상태와 다중 조건을 모두 초기화', 'Reset search, quick filters, assignee/status, and all multi-filter criteria'),
   keywords: 'board reset filters quick multi 보드 필터 초기화 다중',
   requires: { boardOpen: true },
   run: () => { resetBoardFilters(); },
  },
 ];
 if (document.getElementById('openCeoInboxBtn')) {
  const canonCnt = typeof getSimplePendingCount === 'function' ? getSimplePendingCount() : 0;
  quickActions.push({
   id: 'act:open-ceo-inbox',
   kubIcon: 'inbox',
   title: t('CEO 결정 인박스 열기', 'Open CEO Decisions Inbox'),
   subtitle: canonCnt > 0
    ? t('지금 결정 필요 ' + canonCnt + '건 보기', 'View ' + canonCnt + ' CEO decisions needed')
    : t('대표님이 지금 결정할 일 보기', 'View CEO decisions needed'),
   keywords: 'ceo inbox approval decision 인박스 승인 결정',
   meta: canonCnt > 0 ? String(canonCnt) : '',
   run: () => { const btn = document.getElementById('openCeoInboxBtn'); if (btn) btn.click(); },
  });
 }
 for (const qa of quickActions) {
  items.push({ ...qa, group: t('빠른 실행', 'Quick Actions'), meta: qa.meta != null ? qa.meta : '' });
 }
 return items;
}
function buildCommandPaletteCatalog() {
 const ctx = getCommandPaletteContext();
 return filterCommandPaletteRegistryEntries(getCommandPaletteRegistry(ctx), ctx);
}
function syncCommandPaletteActiveDom() {
 const list = $('cmdPaletteList'), input = $('cmdPaletteInput');
 if (!list || !input) return;
 const opts = [...list.querySelectorAll('.cmd-palette-item')];
 if (!opts.length) {
  input.removeAttribute('aria-activedescendant');
  return;
 }
 cmdPaletteActiveIdx = Math.max(0, Math.min(cmdPaletteActiveIdx, opts.length - 1));
 opts.forEach((btn, idx) => {
  const isAct = idx === cmdPaletteActiveIdx;
  btn.classList.toggle('active', isAct);
  btn.setAttribute('aria-selected', String(isAct));
  if (isAct) {
   input.setAttribute('aria-activedescendant', btn.id);
   if (typeof btn.scrollIntoView === 'function') btn.scrollIntoView({ block: 'nearest' });
  }
 });
}
function resolveQuickCommandDmTarget(botQuery) {
 const ql = String(botQuery || '').toLowerCase();
 if (!ql) return null;
 return botPeers().find(p => p.id.toLowerCase() === ql || peerLabel(p).toLowerCase().includes(ql)) || null;
}
function buildQuickCommandResolvedTarget(quickCmd) {
 if (!quickCmd || typeof quickCmd !== 'object') return null;
 if (quickCmd.type === 'task') {
  return { type: 'task', title: String(quickCmd.title || '') };
 }
 if (quickCmd.type === 'dm') {
  const bot = resolveQuickCommandDmTarget(quickCmd.botQuery);
  return {
   type: 'dm',
   botQuery: String(quickCmd.botQuery || ''),
   message: String(quickCmd.message || ''),
   recipientId: bot ? String(bot.id) : '',
   recipientLabel: bot ? peerLabel(bot) : '',
  };
 }
 return null;
}
function buildQuickCommandConfirmPrompt(payload) {
 if (!payload || typeof payload !== 'object') {
  return {
   ko: '이 명령을 실행할까요? 확인하려면 Enter를 한 번 더 누르세요.',
   en: 'Run this command? Press Enter again to confirm.',
  };
 }
 if (payload.type === 'dm') {
  const targetLabel = payload.recipientId
   ? '@' + payload.recipientLabel + ' (' + payload.recipientId + ')'
   : '@' + payload.botQuery + ' (' + t('대상 없음', 'not found') + ')';
  return {
   ko: targetLabel + '에게 DM “' + payload.message + '”을(를) 보낼까요? 확인하려면 Enter를 한 번 더 누르세요.',
   en: 'Send DM "' + payload.message + '" to ' + targetLabel + '? Press Enter again to confirm.',
  };
 }
 return {
  ko: '업무 “' + payload.title + '”을(를) 만들까요? 확인하려면 Enter를 한 번 더 누르세요.',
  en: 'Create task "' + payload.title + '"? Press Enter again to confirm.',
 };
}
function defineImmutableCmdProp(item, key, value) {
 Object.defineProperty(item, key, { value, writable: false, enumerable: true, configurable: false });
}
function decorateQuickCommandPaletteItem(item, quickCmd) {
 item.destructive = true;
 item.isQuickCmd = true;
 if (!quickCmd || quickCmd.type !== 'task') {
  if (quickCmd && quickCmd.type === 'dm') {
   item.confirmPrompt = {
    ko: '@' + quickCmd.botQuery + '에게 DM “' + quickCmd.message + '”을(를) 보낼까요? 확인하려면 Enter를 한 번 더 누르세요.',
    en: 'Send DM "' + quickCmd.message + '" to @' + quickCmd.botQuery + '? Press Enter again to confirm.',
   };
  }
  return item;
 }
 const payload = { type: 'task', title: String(quickCmd.title || '') };
 defineImmutableCmdProp(item, 'payloadKey', String(item.id || 'qcmd') + ':' + JSON.stringify(payload));
 defineImmutableCmdProp(item, 'resolvedTarget', Object.freeze(payload));
 defineImmutableCmdProp(item, 'resolvedTargetId', payload.recipientId || null);
 item.confirmPrompt = buildQuickCommandConfirmPrompt(payload);
 return item;
}
function buildQuickCommandArmedSnapshot(item) {
 const quickCmd = item && item.quickCmd;
 if (!quickCmd || typeof quickCmd !== 'object') return null;
 let targetPeer = null;
 if (quickCmd.type === 'dm') {
  const bot = resolveQuickCommandDmTarget(quickCmd.botQuery);
  if (!bot) return null;
  targetPeer = Object.freeze({ ...bot });
 }
 const payload = buildQuickCommandResolvedTarget(quickCmd);
 if (!payload) return null;
 if (payload.type === 'dm' && !payload.recipientId) return null;
 const frozenPayload = Object.freeze(payload);
 return Object.freeze({
  targetPeer,
  targetId: frozenPayload.recipientId || null,
  targetName: frozenPayload.recipientLabel || frozenPayload.title || '',
  key: String(item.id || 'qcmd') + ':' + JSON.stringify(frozenPayload),
  prompt: Object.freeze(buildQuickCommandConfirmPrompt(frozenPayload)),
  payload: frozenPayload,
 });
}
function renderCommandPaletteConfirmBar() {
 const bar = $('cmdPaletteConfirmBar'), txt = $('cmdPaletteConfirmText'), okBtn = $('cmdPaletteConfirmBtn'), cancelBtn = $('cmdPaletteCancelConfirmBtn');
 if (!bar) return;
 if (!cmdPalettePendingConfirm) {
  const dlg = $('cmdPaletteDialog'), input = $('cmdPaletteInput'), active = document.activeElement;
  if ((!dlg || dlg.open) && input && active && typeof bar.contains === 'function' && bar.contains(active) && typeof input.focus === 'function') input.focus();
  bar.hidden = true;
  if (txt) txt.textContent = '';
  return;
 }
 const item = cmdPalettePendingConfirm.item;
 const prompt = cmdPalettePendingConfirm.prompt || (item && item.confirmPrompt);
 if (txt) txt.textContent = prompt && typeof prompt === 'object' ? t(prompt.ko, prompt.en) : text(prompt || t('이 명령을 실행할까요?', 'Run this command?'));
 if (okBtn) {
  okBtn.type = 'button';
  okBtn.textContent = t('확인 실행', 'Confirm');
  okBtn.setAttribute('aria-label', t('명령 실행 확인', 'Confirm command execution'));
 }
 if (cancelBtn) {
  cancelBtn.type = 'button';
  cancelBtn.textContent = t('취소', 'Cancel');
  cancelBtn.setAttribute('aria-label', t('명령 실행 확인 취소', 'Cancel command confirmation'));
 }
 bar.hidden = false;
}
function invalidateCommandPalettePendingConfirm() {
 if (!cmdPalettePendingConfirm) return;
 cmdPalettePendingConfirm = null;
 renderCommandPaletteConfirmBar();
}
function focusCommandPaletteInput() {
 const input = $('cmdPaletteInput');
 if (input && typeof input.focus === 'function') input.focus();
}
function armCommandPaletteItem(item) {
 if (!item) return false;
 const armedSnapshot = item.isQuickCmd ? buildQuickCommandArmedSnapshot(item) : null;
 if (item.isQuickCmd && !armedSnapshot) {
  if (item.quickCmd && item.quickCmd.type === 'dm') showToast(t('대상 봇을 찾을 수 없습니다: @' + item.quickCmd.botQuery, 'Bot not found: @' + item.quickCmd.botQuery), 'warn');
  renderCommandPaletteConfirmBar();
  focusCommandPaletteInput();
  return false;
 }
 cmdPalettePendingConfirm = {
  id: String(item.id || ''),
  payloadKey: armedSnapshot ? armedSnapshot.key : item.payloadKey,
  resolvedTargetId: armedSnapshot ? armedSnapshot.targetId : (item.resolvedTargetId || null),
  item,
  armed: armedSnapshot,
  prompt: armedSnapshot ? armedSnapshot.prompt : item.confirmPrompt,
 };
 renderCommandPaletteConfirmBar();
 focusCommandPaletteInput();
 return true;
}
function verifyCommandPalettePendingConfirm(pending) {
 if (!pending || !pending.item || pending.item.id !== pending.id) return false;
 const item = pending.item;
 if (item.isQuickCmd) {
  const armed = pending.armed;
  if (!armed || pending.payloadKey !== armed.key) return false;
  const payload = armed.payload;
  if (!payload || armed.key !== String(item.id || 'qcmd') + ':' + JSON.stringify(payload)) return false;
  if (item.payloadKey && item.payloadKey !== pending.payloadKey) return false;
  if (item.id === 'qcmd:dm') {
   if (!payload || payload.type !== 'dm' || !payload.recipientId || payload.recipientId !== pending.resolvedTargetId) return false;
   const current = resolveQuickCommandDmTarget(payload.botQuery);
   if (!current || String(current.id) !== String(pending.resolvedTargetId)) return false;
  }
  return true;
 }
 if (item.payloadKey !== pending.payloadKey) return false;
 const payload = item.resolvedTarget;
 if (item.id === 'qcmd:dm') {
  if (!payload || payload.type !== 'dm' || !payload.recipientId || payload.recipientId !== pending.resolvedTargetId) return false;
  const current = resolveQuickCommandDmTarget(payload.botQuery);
  if (!current || String(current.id) !== String(pending.resolvedTargetId)) return false;
 }
 return true;
}
function executeCommandPaletteItem(item, confirmation = null) {
 if (!item || typeof item.run !== 'function') return;
 const ctx = getCommandPaletteContext();
 if (!item.isQuickCmd && typeof cmdRecentStore !== 'undefined' && cmdRecentStore) cmdRecentStore.record(item);
 cmdPaletteSuppressFocusRestore = true;
 const dlg = $('cmdPaletteDialog');
 if (dlg && dlg.open) dlg.close();
 item.run(ctx, confirmation);
}
function commitCommandPalettePendingConfirm() {
 const pending = cmdPalettePendingConfirm;
 if (!pending) return false;
 if (!verifyCommandPalettePendingConfirm(pending)) {
  invalidateCommandPalettePendingConfirm();
  focusCommandPaletteInput();
  return false;
 }
 cmdPalettePendingConfirm = null;
 renderCommandPaletteConfirmBar();
 executeCommandPaletteItem(pending.item, pending);
 return true;
}
function cancelCommandPalettePendingConfirm() {
 if (!cmdPalettePendingConfirm) return;
 invalidateCommandPalettePendingConfirm();
 focusCommandPaletteInput();
}
function activateCommandPaletteItem(item, idx, source) {
 if (!item) return;
 if (Number.isInteger(idx)) {
  cmdPaletteActiveIdx = idx;
  syncCommandPaletteActiveDom();
 }
 if (!item.destructive) {
  executeCommandPaletteItem(item);
  return;
 }
 const pending = cmdPalettePendingConfirm;
 const sameArmed = pending && pending.id === String(item.id || '') && (pending.item === item || pending.payloadKey === item.payloadKey);
 if (sameArmed) {
  if (source === 'enter-input') commitCommandPalettePendingConfirm();
  else focusCommandPaletteInput();
  return;
 }
 if (pending) invalidateCommandPalettePendingConfirm();
 armCommandPaletteItem(item);
}
function renderCommandPalette() {
 invalidateCommandPalettePendingConfirm();
 const list = $('cmdPaletteList'), input = $('cmdPaletteInput'), cnt = $('cmdPaletteCount');
 if (!list || !input) return;
 const query = input.value || '';
 const catalog = buildCommandPaletteCatalog();
 const quickCmd = typeof parseQuickCommandInput === 'function' ? parseQuickCommandInput(query) : null;
 let matched = filterCommandPaletteItems(catalog, query);
 if (quickCmd) {
  const qItem = quickCmd.type === 'task'
   ? {
      id: 'qcmd:task',
      kubIcon: 'pin',
      title: t('빠른 업무 생성: ' + quickCmd.title, 'Quick Task: ' + quickCmd.title),
      subtitle: t('> task: Enter 두 번으로 확인 후 등록', '> task: press Enter twice to create'),
      group: t('빠른 명령', 'Quick Command'),
      meta: 'POST /api/tasks',
      quickCmd,
      run: (ctx, confirmation) => { if (typeof runQuickPaletteCommand === 'function') runQuickPaletteCommand(quickCmd, confirmation && confirmation.resolvedTargetId); },
     }
   : {
      id: 'qcmd:dm',
      kubIcon: 'chat',
      title: t('빠른 DM @' + quickCmd.botQuery + ': ' + quickCmd.message, 'Quick DM @' + quickCmd.botQuery + ': ' + quickCmd.message),
      subtitle: t('> dm @bot: Enter 두 번으로 확인 후 전송', '> dm @bot: press Enter twice to send'),
      group: t('빠른 명령', 'Quick Command'),
      meta: 'DM',
      quickCmd,
      run: (ctx, confirmation) => { if (typeof runQuickPaletteCommand === 'function') runQuickPaletteCommand(quickCmd, confirmation && confirmation.resolvedTargetId); },
     };
  decorateQuickCommandPaletteItem(qItem, quickCmd);
  matched = [qItem, ...matched];
 } else if (!query.trim() && typeof cmdRecentStore !== 'undefined' && cmdRecentStore) {
  const recentEntries = cmdRecentStore.list();
  const byId = new Map(catalog.map(c => [c.id, c]));
  const recentItems = recentEntries
   .map(r => byId.get(r.id))
   .filter(Boolean)
   .map(c => ({ ...c, group: t('최근 명령', 'Recent'), isRecent: true }));
  if (recentItems.length) {
   const seenRecent = new Set(recentItems.map(r => r.id));
   matched = [...recentItems, ...matched.filter(c => !seenRecent.has(c.id))];
  }
 }
 cmdPaletteItems = matched;
 if (cnt) cnt.textContent = String(cmdPaletteItems.length) + t('건', ' items');
 list.replaceChildren();
 if (!cmdPaletteItems.length) {
  input.removeAttribute('aria-activedescendant');
  const box = el('div', 'empty-state');
  box.append(el('p', 'empty', t('일치하는 대화방, 업무 또는 명령이 없습니다.', 'No matching rooms, tasks, or actions.')));
  const resetBtn = el('button', 'empty-state-cta', t('검색어 지우기', 'Clear search'));
  resetBtn.type = 'button';
  resetBtn.addEventListener('click', () => {
   input.value = '';
   renderCommandPalette();
   input.focus();
  });
  box.append(resetBtn);
  list.append(box);
  return;
 }
 cmdPaletteActiveIdx = Math.max(0, Math.min(cmdPaletteActiveIdx, cmdPaletteItems.length - 1));
 let lastGroup = '';
 cmdPaletteItems.forEach((item, idx) => {
  if ((!query.trim() || item.isQuickCmd) && item.group && item.group !== lastGroup) {
   lastGroup = item.group;
   list.append(el('div', 'cmd-palette-sec', item.group));
  }
  const btn = el('button', 'cmd-palette-item' + (idx === cmdPaletteActiveIdx ? ' active' : ''));
  btn.type = 'button';
  btn.id = 'cmdOpt-' + idx;
  btn.setAttribute('role', 'option');
  btn.setAttribute('aria-selected', String(idx === cmdPaletteActiveIdx));
  const left = el('span', 'cmd-palette-item-left');
  const ico = el('span', 'cmd-palette-item-ico');
  ico.setAttribute('aria-hidden', 'true');
  ico.append(createKubaiIcon(item.kubIcon || 'chevron', { size: 'sm' }));
  const txt = el('span', 'cmd-palette-item-text');
  const titleSpan = el('span', 'cmd-palette-item-title');
  const segs = (!item.isQuickCmd && query.trim() && typeof splitHighlightSegments === 'function')
   ? splitHighlightSegments(item.title, query)
   : [{ text: item.title, match: false }];
  for (const seg of segs) {
   if (seg.match) {
    const mk = document.createElement('mark');
    mk.className = 'cmd-hl';
    mk.textContent = seg.text;
    titleSpan.append(mk);
   } else {
    titleSpan.append(document.createTextNode(seg.text));
   }
  }
  txt.append(titleSpan);
  if (item.subtitle) txt.append(el('span', 'cmd-palette-item-sub', item.subtitle));
  left.append(ico, txt);
  btn.append(left);
  if (item.isRecent) btn.append(el('span', 'cmd-recent-badge', t('최근', 'Recent')));
  else if (item.meta) btn.append(el('span', 'cmd-palette-item-meta', item.meta));
  btn.addEventListener('mousemove', () => {
   if (cmdPaletteActiveIdx !== idx) {
    invalidateCommandPalettePendingConfirm();
    cmdPaletteActiveIdx = idx;
    syncCommandPaletteActiveDom();
   }
  });
  btn.addEventListener('click', () => activateCommandPaletteItem(item, idx, 'row-click'));
  list.append(btn);
 });
 syncCommandPaletteActiveDom();
}
function openCommandPalette() {
 const dlg = $('cmdPaletteDialog'), input = $('cmdPaletteInput');
 if (!dlg || !input) return;
 if (typeof markOnboardingMilestone === 'function') markOnboardingMilestone('cmdk');
 if (dlg.open) { input.focus(); input.select(); return; }
 cmdPalettePrevFocus = document.activeElement;
 cmdPaletteSuppressFocusRestore = false;
 cmdPalettePendingConfirm = null;
 cmdPaletteActiveIdx = 0;
 input.value = '';
 renderCommandPaletteConfirmBar();
 renderCommandPalette();
 dlg.showModal();
 input.focus();
}
function closeCommandPalette(restoreFocus = true) {
 const dlg = $('cmdPaletteDialog');
 invalidateCommandPalettePendingConfirm();
 if (!dlg || !dlg.open) return;
 if (!restoreFocus) cmdPaletteSuppressFocusRestore = true;
 dlg.close();
}
function moveCommandPaletteActive(delta) {
 invalidateCommandPalettePendingConfirm();
 if (!cmdPaletteItems.length) return;
 cmdPaletteActiveIdx = (cmdPaletteActiveIdx + delta + cmdPaletteItems.length) % cmdPaletteItems.length;
 syncCommandPaletteActiveDom();
}
function handleCommandPaletteEscapeDecision(event) {
 if (event) {
  event.preventDefault();
  event.stopPropagation();
 }
 if (cmdPalettePendingConfirm) {
  cancelCommandPalettePendingConfirm();
  return;
 }
 closeCommandPalette(true);
}
function handleCommandPaletteKeydown(event) {
 const key = event.key;
 const isEnterOrEscape = key === 'Enter' || key === 'Escape' || key === 'Esc';
 if (isEnterOrEscape && (event.repeat || event.isComposing || event.keyCode === 229)) {
  event.preventDefault();
  event.stopPropagation();
  return;
 }
 if (key === 'ArrowDown') {
  event.preventDefault();
  event.stopPropagation();
  moveCommandPaletteActive(1);
  return;
 }
 if (key === 'ArrowUp') {
  event.preventDefault();
  event.stopPropagation();
  moveCommandPaletteActive(-1);
  return;
 }
 if (key === 'Escape' || key === 'Esc') {
  handleCommandPaletteEscapeDecision(event);
  return;
 }
 if (key !== 'Enter') return;
 const target = event.target;
 if (target && (target.id === 'cmdPaletteCancelConfirmBtn' || target.id === 'cmdPaletteConfirmBtn')) return;
 event.preventDefault();
 event.stopPropagation();
 const row = target && typeof target.closest === 'function' ? target.closest('.cmd-palette-item') : null;
 if (row && row.id && row.id.startsWith('cmdOpt-')) {
  const rowIdx = Number(row.id.slice('cmdOpt-'.length));
  activateCommandPaletteItem(cmdPaletteItems[rowIdx], rowIdx, 'row-enter');
  return;
 }
 if (target && target.id === 'cmdPaletteInput') {
  activateCommandPaletteItem(cmdPaletteItems[cmdPaletteActiveIdx], cmdPaletteActiveIdx, 'enter-input');
 }
}
function renderShortcutCheatsheet() {
 const list = $('shortcutCheatsheetList');
 if (!list) return;
 const rows = [
  { keys: ['⌘K', 'Ctrl+K'], desc: t('명령 팔레트 열기 / 닫기', 'Open / toggle Command Palette') },
  { keys: ['⌘⇧F', 'Ctrl+Shift+F'], desc: t('전체 검색 열기 (메시지 · 업무 · 봇)', 'Open Global Search (Messages · Tasks · Bots)') },
  { keys: ['?'], desc: t('키보드 단축키 안내 열기', 'Open Keyboard Shortcuts') },
  { keys: ['/'], desc: t('활성 검색창 포커스 (대화방 / 현황판 / 팔레트)', 'Focus active search (Rooms / Board / Palette)') },
  { keys: ['⌘F', 'Ctrl+F'], desc: t('대화방 내 메시지 검색 (대화방 열림 시)', 'In-room message search (when Chat is open)') },
  { keys: ['Alt+↑', 'Alt+↓'], desc: t('대화방 위/아래 이동 (대화방 열림 시)', 'Step through visible rooms (when Chat is open)') },
  { keys: ['j', 'k'], desc: t('목록 다음 / 이전 항목 선택 (대화방 · 업무 보드)', 'Next / previous item in room or board list') },
  { keys: ['c'], desc: t('새 업무 바로 만들기', 'Create a new task') },
  { keys: ['g b', 'g m', 'g t', 'g h'], desc: t('보드 / 대화방 / 토폴로지 / 오늘 요약으로 이동', 'Go to Board / Messenger / Topology / Today') },
  { keys: ['⌘\\', 'Ctrl+\\'], desc: t('집중 모드 (Zen Mode) 전환', 'Toggle Zen / Focus mode') },
  { keys: ['Enter'], desc: t('메시지 전송 / 선택 실행 · 위험 명령은 두 번 확인 (Shift+Enter 줄바꿈)', 'Send message / run selection · destructive commands need a second Enter (Shift+Enter newline)') },
  { keys: ['Esc'], desc: t('팔레트 확인 취소 후 닫기 · 검색 · 대화창 닫기', 'Cancel palette confirmation first, then close dialogs or search') },
 ];
 list.replaceChildren();
 for (const row of rows) {
  const item = el('div', 'shortcut-row');
  item.append(el('span', '', row.desc));
  const keysWrap = el('span', 'shortcut-keys');
  for (const k of row.keys) keysWrap.append(el('kbd', 'cmd-kbd', k));
  item.append(keysWrap);
  list.append(item);
 }
}
function openShortcutCheatsheet() {
 const dlg = $('shortcutCheatsheetDialog');
 if (!dlg) return;
 if (dlg.open) return;
 shortcutPrevFocus = document.activeElement;
 renderShortcutCheatsheet();
 dlg.showModal();
 if ($('shortcutDialogClose')) $('shortcutDialogClose').focus();
}
function closeShortcutCheatsheet() {
 const dlg = $('shortcutCheatsheetDialog');
 if (dlg && dlg.open) dlg.close();
}
if ($('cmdPaletteBtn')) $('cmdPaletteBtn').addEventListener('click', () => openCommandPalette());
if ($('cmdPaletteInput')) {
 $('cmdPaletteInput').addEventListener('input', () => {
  invalidateCommandPalettePendingConfirm();
  cmdPaletteActiveIdx = 0;
  renderCommandPalette();
 });
}
if ($('cmdPaletteConfirmBtn')) $('cmdPaletteConfirmBtn').addEventListener('click', () => { commitCommandPalettePendingConfirm(); });
if ($('cmdPaletteCancelConfirmBtn')) $('cmdPaletteCancelConfirmBtn').addEventListener('click', () => { cancelCommandPalettePendingConfirm(); });
if ($('cmdPaletteDialog')) {
 $('cmdPaletteDialog').setAttribute('tabindex', '-1');
 $('cmdPaletteDialog').addEventListener('keydown', event => handleCommandPaletteKeydown(event));
 $('cmdPaletteDialog').addEventListener('click', event => { if (event.target === $('cmdPaletteDialog')) closeCommandPalette(true); });
 $('cmdPaletteDialog').addEventListener('cancel', event => { handleCommandPaletteEscapeDecision(event); });
 $('cmdPaletteDialog').addEventListener('close', () => {
  invalidateCommandPalettePendingConfirm();
  const prev = cmdPalettePrevFocus;
  const suppress = cmdPaletteSuppressFocusRestore;
  const closedDlg = $('cmdPaletteDialog');
  cmdPalettePrevFocus = null;
  cmdPaletteSuppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => {
    try {
     const palette = $('cmdPaletteDialog');
     if (palette && palette.open) return;
     const active = document.activeElement;
     const activeDialog = active && typeof active.closest === 'function' ? active.closest('dialog[open]') : null;
     const prevDialog = typeof prev.closest === 'function' ? prev.closest('dialog') : null;
     if (activeDialog && activeDialog !== closedDlg && activeDialog !== prevDialog) return;
     if (!prev.isConnected) return;
     prev.focus();
    } catch {}
   });
  }
 });
}
if ($('shortcutDialogClose')) $('shortcutDialogClose').addEventListener('click', closeShortcutCheatsheet);
if ($('shortcutCheatsheetDialog')) {
 $('shortcutCheatsheetDialog').addEventListener('click', event => { if (event.target === $('shortcutCheatsheetDialog')) closeShortcutCheatsheet(); });
 $('shortcutCheatsheetDialog').addEventListener('cancel', event => { event.preventDefault(); closeShortcutCheatsheet(); });
 $('shortcutCheatsheetDialog').addEventListener('close', () => {
  const prev = shortcutPrevFocus;
  shortcutPrevFocus = null;
  if (prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}
// --- W2: Mobile VisualViewport Height Sync (--ktm-vvh) ---
function syncVisualViewportHeight() {
 try {
  if (!window.visualViewport) return;
  const vh = Math.round(window.visualViewport.height);
  if (vh > 180) document.documentElement.style.setProperty('--ktm-vvh', vh + 'px');
 } catch {}
}
if (typeof window !== 'undefined' && window.visualViewport) {
 syncVisualViewportHeight();
 window.visualViewport.addEventListener('resize', syncVisualViewportHeight, { passive: true });
 window.visualViewport.addEventListener('scroll', syncVisualViewportHeight, { passive: true });
}
document.addEventListener('keydown',event => {
 const keyLower = (event.key || '').toLowerCase();
 // 1) Global Cmd+K / Ctrl+K -> toggle Command Palette
 if ((event.metaKey || event.ctrlKey) && !event.altKey && keyLower === 'k') {
  event.preventDefault();
  const dlg = $('cmdPaletteDialog');
  if (dlg && dlg.open) closeCommandPalette(true);
  else openCommandPalette();
  return;
 }
 // 1.2) Global Cmd+\ / Ctrl+\ -> toggle Zen / Focus Mode (#75)
 if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key === '\\') {
  event.preventDefault();
  if (typeof toggleZenMode === 'function') toggleZenMode();
  return;
 }
 // 1.5) Global Cmd+Shift+F / Ctrl+Shift+F -> toggle Global Cross-Room Search
 if ((event.metaKey || event.ctrlKey) && event.shiftKey && !event.altKey && keyLower === 'f') {
  event.preventDefault();
  const gsDlg = $('globalSearchDialog');
  if (gsDlg && gsDlg.open) { if (typeof closeGlobalSearch === 'function') closeGlobalSearch(true); }
  else if (typeof openGlobalSearch === 'function') openGlobalSearch();
  return;
 }
 // 2) Ctrl+F / Cmd+F inside Messenger -> open in-room message search
 if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && keyLower === 'f') {
  const mDlg = $('messengerDialog'), cmdDlg = $('cmdPaletteDialog'), gsDlg = $('globalSearchDialog');
  if (mDlg && mDlg.open && !(cmdDlg && cmdDlg.open) && !(gsDlg && gsDlg.open) && typeof openKtmRoomSearch === 'function') {
   event.preventDefault();
   openKtmRoomSearch();
   return;
  }
 }
 // 2.5) Alt+Shift+ArrowDown -> Smart Next Unread / Needs You catch-up (guarded against inputs/IME)
 if (event.altKey && event.shiftKey && !event.ctrlKey && !event.metaKey && event.key === 'ArrowDown') {
  if (!event.isComposing && event.keyCode !== 229 && !isTypingElement(document.activeElement)) {
   const mDlg = $('messengerDialog'), cmdDlg = $('cmdPaletteDialog'), scDlg = $('shortcutCheatsheetDialog'), afDlg = $('activityFeedDialog');
   if (mDlg && mDlg.open && !(cmdDlg && cmdDlg.open) && !(scDlg && scDlg.open) && !(afDlg && afDlg.open)) {
    event.preventDefault();
    if (typeof jumpToNextNeedsYouRoom === 'function') jumpToNextNeedsYouRoom();
    return;
   }
  }
 }
 // 3) Alt+ArrowUp / Alt+ArrowDown inside Messenger -> step through visible rooms
 if (event.altKey && !event.shiftKey && !event.ctrlKey && !event.metaKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
  const mDlg = $('messengerDialog'), cmdDlg = $('cmdPaletteDialog'), scDlg = $('shortcutCheatsheetDialog');
  if (mDlg && mDlg.open && !(cmdDlg && cmdDlg.open) && !(scDlg && scDlg.open)) {
   const roomButtons = [...($('ktmRoomList') ? $('ktmRoomList').querySelectorAll('.ktm-room-item[data-room-id]') : [])];
   if (roomButtons.length > 1) {
    event.preventDefault();
    const curIdx = roomButtons.findIndex(b => b.dataset.roomId === activeRoomId);
    const delta = event.key === 'ArrowDown' ? 1 : -1;
    const nextIdx = curIdx >= 0 ? (curIdx + delta + roomButtons.length) % roomButtons.length : 0;
    const nextId = roomButtons[nextIdx] && roomButtons[nextIdx].dataset.roomId;
    if (nextId && typeof selectMessengerRoom === 'function') selectMessengerRoom(nextId);
    return;
   }
  }
 }
 // 4) '?' shortcut cheatsheet (only when not typing)
 if (event.key === '?' && !event.ctrlKey && !event.metaKey && !event.altKey && !isTypingElement(document.activeElement)) {
  event.preventDefault();
  const scDlg = $('shortcutCheatsheetDialog');
  if (scDlg && scDlg.open) closeShortcutCheatsheet();
  else openShortcutCheatsheet();
  return;
 }
 // 5) '/' focus active search (only when not typing)
 if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey && !isTypingElement(document.activeElement)) {
  event.preventDefault();
  const mDlg = $('messengerDialog');
  if (mDlg && mDlg.open && $('ktmSidebarSearch') && $('ktmSidebarSearch').offsetParent !== null) {
   $('ktmSidebarSearch').focus();
   $('ktmSidebarSearch').select();
  } else if (boardOpen && $('boardSearch')) {
   $('boardSearch').focus();
   $('boardSearch').select();
  } else {
   openCommandPalette();
  }
  return;
 }
 // 5.5) Linear j/k list nav & chord shortcuts (c, g b, g m, g t, g h) (#55)
 if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing && event.keyCode !== 229 && typeof dispatchLinearKeyboardShortcut === 'function') {
  if (dispatchLinearKeyboardShortcut(event)) return;
 }
 if (event.key !== 'Escape') return;
 if ($('boardChallengePopover') && !$('boardChallengePopover').hidden) { event.preventDefault(); event.stopPropagation(); if (typeof closeBoardChallengePopover === 'function') closeBoardChallengePopover(true); return; }
 if ($('boardColFilterPopover') && !$('boardColFilterPopover').hidden) { event.preventDefault(); event.stopPropagation(); if (typeof closeBoardColFilterPopover === 'function') closeBoardColFilterPopover(true); return; }
 if ($('topoContextMenu') && !$('topoContextMenu').hidden) { event.preventDefault(); event.stopPropagation(); if (typeof closeTopoContextMenu === 'function') closeTopoContextMenu(); return; }
 if ($('boardMultiFilterPopover') && !$('boardMultiFilterPopover').hidden) { event.preventDefault(); event.stopPropagation(); if (typeof closeBoardMultiFilter === 'function') closeBoardMultiFilter(true); return; }
 if ($('todayOverviewDialog') && $('todayOverviewDialog').open) { event.preventDefault(); event.stopPropagation(); if (typeof closeTodayOverviewDialog === 'function') closeTodayOverviewDialog(true); return; }
 if ($('activityFeedDialog') && $('activityFeedDialog').open) { event.preventDefault(); event.stopPropagation(); if (typeof closeActivityFeedDialog === 'function') closeActivityFeedDialog(true); return; }
 if ($('codeArtifactDialog') && $('codeArtifactDialog').open) { event.preventDefault(); event.stopPropagation(); if (typeof closeCodeArtifactDialog === 'function') closeCodeArtifactDialog(true); return; }
 if ($('globalSearchDialog') && $('globalSearchDialog').open) { event.preventDefault(); if (typeof closeGlobalSearch === 'function') closeGlobalSearch(true); return; }
 if ($('cmdPaletteDialog') && $('cmdPaletteDialog').open) { event.preventDefault(); closeCommandPalette(true); return; }
 if ($('shortcutCheatsheetDialog') && $('shortcutCheatsheetDialog').open) { event.preventDefault(); closeShortcutCheatsheet(); return; }
 // In-chat approval sheet sits above the chat pane: Escape closes only the sheet.
 if ($('ktmApprovalFormSheet') && !$('ktmApprovalFormSheet').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  event.stopPropagation();
  if (typeof closeInChatApprovalForm === 'function') closeInChatApprovalForm(true);
  return;
 }
 if ($('ktmGalleryDrawer') && !$('ktmGalleryDrawer').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  event.stopPropagation();
  if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(true);
  return;
 }
 if ($('ktmThreadDrawer') && !$('ktmThreadDrawer').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  event.stopPropagation();
  if (typeof closeThreadDrawer === 'function') closeThreadDrawer(true);
  return;
 }
 if ($('ktmRoomSearchBar') && !$('ktmRoomSearchBar').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  if (typeof closeKtmRoomSearch === 'function') closeKtmRoomSearch(true);
  return;
 }
 if ($('ktmBookmarksPopover') && !$('ktmBookmarksPopover').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(true);
  return;
 }
 if ($('ktmApprovalsPopover') && !$('ktmApprovalsPopover').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(true);
  return;
 }
 if ($('boardExportMenu') && !$('boardExportMenu').hidden && boardOpen) {
  event.preventDefault();
  if (typeof closeBoardExportMenu === 'function') closeBoardExportMenu(true);
  return;
 }
 if ($('taskInspectorDrawer') && !$('taskInspectorDrawer').hidden) {
  event.preventDefault();
  if (typeof closeTaskInspector === 'function') closeTaskInspector(true);
  return;
 }
 const popover = $('pairPopover');
 if (popover && !popover.hidden) { event.preventDefault(); closePairPopover(); return; }
 const hp = $('hostPopover');
 if (hp && !hp.hidden) { event.preventDefault(); closeHostPopover(); }
});
let inspectorCollapsed = true;
try { inspectorCollapsed = localStorage.getItem('peers_bridge.inspectorCollapsed') !== '0'; } catch {}
function currentInspectorWidth() { const inspector = document.querySelector('.inspector'), w = inspector ? inspector.getBoundingClientRect().width : 0; return w > 0 ? w : (window.innerWidth <= 1050 ? 350 : 380); }
function setInspectorCollapsed(collapsed, options = {}) {
 inspectorCollapsed = !!collapsed;
 const workspace = $('workspace'), btn = $('toggleInspector');
 if (workspace) workspace.classList.toggle('inspector-collapsed', inspectorCollapsed);
 if (btn) {
  btn.setAttribute('aria-pressed', String(!inspectorCollapsed));
  btn.title = inspectorCollapsed ? t('우측 봇 관리 패널 열기','Open Bot Manager panel') : t('우측 봇 관리 패널 닫기','Close Bot Manager panel');
  btn.setAttribute('aria-label', btn.title);
 }
 if (options.persist !== false) savePreference('peers_bridge.inspectorCollapsed', inspectorCollapsed ? '1' : '0');
 updateCanvasSubtitle();
 if (!inspectorCollapsed) updateSplitterAria(currentInspectorWidth());
 if (options.refit !== false) {
  requestAnimationFrame(() => {
   if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds, topologySize); fitRefWidth = camera.w; applyCamera(); }
   else if (atFit) renderTopology();
  });
 }
}
$('toggleInspector').addEventListener('click', () => {
 const inBoardMode = typeof boardOpen !== 'undefined' && boardOpen;
 const inScheduleMode = typeof scheduleOpen !== 'undefined' && scheduleOpen;
 if (inBoardMode || inScheduleMode) {
  if (inBoardMode && typeof setBoardMode === 'function') setBoardMode(false, true);
  if (inScheduleMode && typeof setScheduleMode === 'function') setScheduleMode(false, true);
  if (typeof closeMoreToolsMenu === 'function') closeMoreToolsMenu(false);
  setInspectorCollapsed(false);
  return;
 }
 setInspectorCollapsed(!inspectorCollapsed);
});
$('collapseInspector').addEventListener('click',() => setInspectorCollapsed(true));
if ($('inspectorBackdrop')) $('inspectorBackdrop').addEventListener('click',() => setInspectorCollapsed(true));
if (window.innerWidth <= 760) inspectorCollapsed = true;
setInspectorCollapsed(inspectorCollapsed,{persist:false,refit:false});
let instrumentsCollapsed = true;
try {
 const savedInst = localStorage.getItem('peers_bridge.instrumentsCollapsed') || '1';
 instrumentsCollapsed = savedInst !== '0';
} catch {}
function syncInstrumentsToggle() {
 const btn = $('toggleInstruments');
 if (btn) {
  setKubBtnLabel(btn, instrumentsCollapsed ? t('지표 ▾','Metrics ▾') : t('지표 ▴','Metrics ▴'));
  btn.setAttribute('aria-pressed', String(!instrumentsCollapsed));
  btn.setAttribute('aria-expanded', String(!instrumentsCollapsed));
  btn.title = instrumentsCollapsed ? t('상단 지표 바 펼치기','Show metrics bar') : t('상단 지표 바 접기','Hide metrics bar');
  btn.setAttribute('aria-label', btn.title);
 }
 const viewBtn = $('toggleViewSettingsBtn');
 if (viewBtn) {
  setKubBtnLabel(viewBtn, t('보기 설정','View Settings'));
  viewBtn.setAttribute('aria-pressed', String(!instrumentsCollapsed));
  viewBtn.setAttribute('aria-expanded', String(!instrumentsCollapsed));
  viewBtn.title = instrumentsCollapsed ? t('보기 설정 열기','Show view settings') : t('보기 설정 닫기','Hide view settings');
  viewBtn.setAttribute('aria-label', viewBtn.title);
 }
}
function setInstrumentsCollapsed(collapsed, options = {}) {
 instrumentsCollapsed = !!collapsed;
 const chrome = document.querySelector('header.chrome');
 if (chrome) chrome.classList.toggle('instruments-collapsed', instrumentsCollapsed);
 syncInstrumentsToggle();
 if (options.persist !== false) savePreference('peers_bridge.instrumentsCollapsed', instrumentsCollapsed ? '1' : '0');
 if (options.refit !== false) {
  requestAnimationFrame(() => {
   if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds, topologySize); fitRefWidth = camera.w; applyCamera(); }
   else if (atFit) renderTopology();
  });
 }
}
$('toggleInstruments').addEventListener('click',() => setInstrumentsCollapsed(!instrumentsCollapsed));
if ($('toggleViewSettingsBtn')) $('toggleViewSettingsBtn').addEventListener('click',() => setInstrumentsCollapsed(!instrumentsCollapsed));
if ($('mobileInstrumentsClose')) $('mobileInstrumentsClose').addEventListener('click',() => setInstrumentsCollapsed(true));
setInstrumentsCollapsed(instrumentsCollapsed,{persist:false,refit:false});
function updateSplitterAria(width) {
 const splitter = $('inspectorSplitter'), bounds = inspectorWidthBounds(window.innerWidth);
 if (!splitter) return;
 splitter.setAttribute('aria-valuemin',String(bounds.min)); splitter.setAttribute('aria-valuemax',String(Math.max(bounds.min,bounds.max))); splitter.setAttribute('aria-valuenow',String(Math.round(width)));
}
function applyInspectorWidth(width) {
 const workspace = document.querySelector('.workspace');
 if (!workspace) return 0;
 const clamped = clampInspectorWidth(width,window.innerWidth);
 workspace.style.setProperty('--inspector-width',clamped + 'px');
 updateSplitterAria(clamped);
 return clamped;
}
function removeStoredInspectorWidth() { try { localStorage.removeItem('peers_bridge.inspectorWidth'); } catch { status('globalError','Browser storage is unavailable. This width will last only for this page session.'); } }
function resetInspectorWidth() {
 const workspace = document.querySelector('.workspace');
 if (workspace) workspace.style.removeProperty('--inspector-width');
 removeStoredInspectorWidth();
 const width = window.innerWidth <= 1050 ? 350 : 380;
 updateSplitterAria(width);
 if (atFit) renderTopology();
}
function initInspectorSplitter() {
 const splitter = $('inspectorSplitter'), workspace = document.querySelector('.workspace');
 if (!splitter || !workspace) return;
 let dragPointer = null, refitFrame = 0;
 try {
  const raw = localStorage.getItem('peers_bridge.inspectorWidth'), stored = raw == null ? NaN : Number(raw);
  if (Number.isFinite(stored)) applyInspectorWidth(stored); else updateSplitterAria(currentInspectorWidth());
 } catch { updateSplitterAria(currentInspectorWidth()); }
 function scheduleRefit() {
  if (refitFrame) return;
  refitFrame = requestAnimationFrame(() => { refitFrame = 0; if (atFit) renderTopology(); });
 }
 splitter.addEventListener('pointerdown',event => { if (event.button !== 0) return; event.preventDefault(); dragPointer = event.pointerId; workspace.classList.add('resizing'); });
 window.addEventListener('pointermove',event => {
  if (dragPointer == null || event.pointerId !== dragPointer) return;
  applyInspectorWidth(window.innerWidth - event.clientX - 3);
  scheduleRefit();
  event.preventDefault();
 });
 function endDrag(event) {
  if (dragPointer == null || event.pointerId !== dragPointer) return;
  dragPointer = null; workspace.classList.remove('resizing');
  const width = applyInspectorWidth(currentInspectorWidth());
  savePreference('peers_bridge.inspectorWidth',String(width));
 }
 window.addEventListener('pointerup',endDrag);
 window.addEventListener('pointercancel',endDrag);
 splitter.addEventListener('dblclick',resetInspectorWidth);
 splitter.addEventListener('keydown',event => {
  if (event.key === 'Home') { event.preventDefault(); resetInspectorWidth(); return; }
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  event.preventDefault();
  const delta = event.key === 'ArrowLeft' ? 16 : -16, width = applyInspectorWidth(currentInspectorWidth() + delta);
  savePreference('peers_bridge.inspectorWidth',String(width));
  if (atFit) renderTopology();
 });
}
initInspectorSplitter();
const topologyRoot = $('topology');
topologyRoot.addEventListener('wheel',event => {
 if (!topologySize) return;
 event.preventDefault();
 if (!event.ctrlKey && (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY))) {
  const delta = screenDeltaToWorld(event.deltaX,event.deltaY);
  setCamera({x:camera.x + delta.x,y:camera.y + delta.y,w:camera.w,h:camera.h},true);
  return;
 }
 const factor = clampValue(Math.exp(-event.deltaY * (event.ctrlKey ? .01 : .0015)),.75,1.33);
 setCamera(zoomAt(camera,clientToWorld(event.clientX,event.clientY),factor,fitRefWidth || topologySize),true);
},{passive:false});
topologyRoot.addEventListener('gesturestart',event => { event.preventDefault(); },{passive:false});
topologyRoot.addEventListener('gesturechange',event => { event.preventDefault(); },{passive:false});
topologyRoot.addEventListener('pointerdown',topologyPointerDown);
window.addEventListener('pointermove',topologyPointerMove);
window.addEventListener('pointerup',topologyPointerEnd);
window.addEventListener('pointercancel',topologyPointerEnd);
window.addEventListener('resize',() => { if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds,topologySize); fitRefWidth = camera.w; applyCamera(); } });
topologyRoot.addEventListener('keydown',event => {
 if (event.target !== topologyRoot) return;
 if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomStep(1.2); }
 else if (event.key === '-') { event.preventDefault(); zoomStep(1 / 1.2); }
 else if (event.key === '0') { event.preventDefault(); fitTopology(); }
 else if (event.key.startsWith('Arrow')) {
  event.preventDefault();
  const dx = event.key === 'ArrowLeft' ? -40 : event.key === 'ArrowRight' ? 40 : 0, dy = event.key === 'ArrowUp' ? -40 : event.key === 'ArrowDown' ? 40 : 0;
  if (dx || dy) setCamera({x:camera.x + dx,y:camera.y + dy,w:camera.w,h:camera.h},true);
 }
});
$('zoomOut').addEventListener('click',() => zoomStep(1 / 1.2));
$('zoomIn').addEventListener('click',() => zoomStep(1.2));
$('fitCamera').addEventListener('click',fitTopology);
$('autoLayout').addEventListener('click',() => { layout = Object.create(null); saveLayout(); atFit = true; renderTopology(); });

