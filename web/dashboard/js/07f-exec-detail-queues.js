// --- Full-Width Queue Detail Renderer (Issue #494 Stage 2) ---
// Companion module to 07e-exec-detail-workspace.js rendering Human Unread,
// Bot Delivery, and Legacy Orphan full-width tables + server pagination.

function execDwFormatKstHms(iso) {
 const ms = Date.parse(execStr(iso));
 if (!Number.isFinite(ms)) return '';
 try {
  return new Intl.DateTimeFormat('en-GB', {
   timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).format(new Date(ms)) + ' KST';
 } catch {
  return '';
 }
}

// --- 1. Full-Width Queue Detail Renderer (`#detail/queues`) ---
function execDwRenderQueueDetail(host) {
 const tab = execDetailState.queueTab || 'bot';
 const hSt = execDrawersState.human;
 const bSt = execDrawersState.bot;
 const ovQueues = (execActiveOverviewData().kpis && execActiveOverviewData().kpis.queues) || {};

 const humanServerTotal = hSt.data ? execNum(hSt.data.server_total != null ? hSt.data.server_total : hSt.data.total) : execNum(ovQueues.human_unread_total);
 const botServerTotal = bSt.data ? execNum(bSt.data.total) : execNum(ovQueues.bot_delivery_total);
 const orphanServerTotal = bSt.data ? execNum(bSt.orphanTotal || bSt.data.orphan_total) : execNum(ovQueues.orphan_total);

 const refreshBtn = execBtn('exec-mini-btn', execT('새로고침', 'Refresh'), () => {
  if (tab === 'human') void loadExecHumanUnread({ offset: hSt.offset });
  else void loadExecBotDelivery({ offset: bSt.offset, orphanOffset: bSt.orphanOffset });
 }, { 'data-exec-detail-refresh': '1' });

 const topRightNodes = [];
 if (tab === 'orphan') {
  const dismissAllBtn = execBtn('exec-cta-btn', execT('전체 정리', 'Dismiss all'), ev => {
   openExecConfirmModal('orphan_dismiss', { mode: 'all', count: orphanServerTotal }, ev.currentTarget);
  }, { id: 'execOrphanDismissAllBtn', 'data-dismiss-all-orphans': '1' });
  dismissAllBtn.disabled = orphanServerTotal === 0 || bSt.busy;
  topRightNodes.push(dismissAllBtn);
 }
 topRightNodes.push(refreshBtn);

 const topBar = execDwMakeTopBar({
  title: execT('미전달 메시지 큐 상세', 'Undelivered Message Queues'),
  badgeText: tab === 'human'
   ? execT('사람 확인 ' + humanServerTotal + '건', 'Human ' + humanServerTotal)
   : tab === 'bot'
    ? execT('봇 전달 ' + (bSt.botId ? bSt.filteredTotal : botServerTotal) + '건', 'Bot ' + (bSt.botId ? bSt.filteredTotal : botServerTotal))
    : execT('레거시 고아 ' + orphanServerTotal + '건', 'Orphans ' + orphanServerTotal),
  badgeCls: tab === 'bot' && execNum(bSt.data && bSt.data.online_bot_stuck_total) > 0 ? 'is-red' : 'is-amber',
  rightNodes: topRightNodes,
 });

 const shell = execEl('div', 'exec-dw-shell');

 // 3 Queue Tabs
 const tabList = execEl('div', 'exec-dw-tabs');
 tabList.setAttribute('role', 'tablist');
 tabList.setAttribute('aria-label', execT('미전달 큐 분류', 'Queue categories'));
 const switchTab = nextTab => {
  execDetailState.queueTab = nextTab;
  execDwSyncHistory('replace');
  renderExecDetailWorkspace();
  if (nextTab === 'human') void loadExecHumanUnread({ offset: 0 });
  else void loadExecBotDelivery({ offset: 0, orphanOffset: 0 });
 };
 for (const [tKey, tLabel, tCount] of [
  ['human', execT('사람 확인 대기', 'Human Unread'), humanServerTotal],
  ['bot', execT('봇 전달 대기', 'Bot Delivery'), botServerTotal],
  ['orphan', execT('레거시 · 미등록 대상', 'Legacy / Orphans'), orphanServerTotal],
 ]) {
  const tb = execEl('button', 'exec-dw-tab');
  tb.type = 'button';
  tb.setAttribute('role', 'tab');
  tb.setAttribute('aria-selected', String(tab === tKey));
  tb.dataset.execQueueTab = tKey;
  tb.append(execEl('span', '', tLabel), execEl('span', 'exec-dw-tab-count', String(tCount)));
  tb.addEventListener('click', () => switchTab(tKey));
  tabList.append(tb);
 }
 shell.append(tabList);

 const statusBanner = tab === 'human'
  ? execMakeStatusBanner('execHumanQueueStatus', hSt)
  : execMakeStatusBanner('execBotQueueStatus', bSt);
 if (statusBanner) shell.append(statusBanner);

 // Honest live-change notice when actual delivered=0 count changed since the clicked histogram snapshot
 const liveDeltaCheck = (() => {
  const st = tab === 'human' ? hSt : bSt;
  if (!st.ageBucket || st.expectedBucketCount == null || st.loading || !st.data) return null;
  if (tab === 'human' && (st.kind !== 'all' || st.roomId || execStr(st.searchQuery).trim())) return null;
  if (tab === 'bot' && (st.statusFilter !== 'all' || st.botId || execStr(st.searchQuery).trim())) return null;
  if (tab === 'orphan' && execStr(st.searchQuery).trim()) return null;
  const actual = tab === 'human'
   ? execNum(st.total)
   : tab === 'bot'
    ? execNum(st.filteredTotal)
    : execNum(st.orphanFilteredTotal != null ? st.orphanFilteredTotal : st.orphanTotal);
  const expected = execNum(st.expectedBucketCount);
  if (actual === expected) return null;
  return { expected, actual };
 })();
 if (liveDeltaCheck) {
  const notice = execEl('div', 'exec-dw-status is-warn', execT(
   '스냅샷 기준 ' + liveDeltaCheck.expected + '건 → 현재 미전달 ' + liveDeltaCheck.actual + '건 (실제 수신·확인 반영)',
   'Snapshot ' + liveDeltaCheck.expected + ' -> live undelivered ' + liveDeltaCheck.actual + ' (live delivery/ack reflected)',
  ));
  notice.dataset.execLiveDeltaNotice = '1';
  notice.setAttribute('role', 'status');
  shell.append(notice);
  const driftKey = 'queue-drift:' + tab + ':' + liveDeltaCheck.expected + ':' + liveDeltaCheck.actual;
  if (execDetailState.lastDriftRefreshKey !== driftKey) {
   execDetailState.lastDriftRefreshKey = driftKey;
   if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
  }
 }

 // Shared search + filter + sort bar
 const curSt = tab === 'human' ? hSt : bSt;
 const controls = execEl('div', 'exec-dw-controls');
 const cLeft = execEl('div', 'exec-dw-controls-left');
 const searchWrap = execEl('div', 'exec-dw-search-wrap');
 const searchInput = document.createElement('input');
 searchInput.type = 'search';
 searchInput.id = 'execDetailSearchInput';
 searchInput.className = 'exec-dw-search';
 searchInput.value = execStr(curSt.searchQuery);
 searchInput.placeholder = execT('원문, 발신자, 수신자, 방 ID, 오류 검색…', 'Search body, sender, recipient, room, error…');
 searchInput.setAttribute('aria-label', execT('메시지 검색', 'Search queue messages'));
 searchInput.addEventListener('input', () => {
  curSt.searchQuery = searchInput.value;
  if (execDetailState.searchTimer) clearTimeout(execDetailState.searchTimer);
  execDetailState.searchTimer = setTimeout(() => {
   execDwSyncHistory('replace');
   if (tab === 'human') void loadExecHumanUnread({ offset: 0 });
   else void loadExecBotDelivery({ offset: 0, orphanOffset: 0 });
  }, 180);
 });
 searchWrap.append(searchInput);
 cLeft.append(searchWrap);

 const chipRow = execEl('div', 'exec-dw-chip-row');
 if (tab === 'human') {
  const hData = hSt.data || {};
  const kindOpts = [
   ['all', execT('전체 (' + humanServerTotal + ')', 'All (' + humanServerTotal + ')')],
   ['action', execT('확인 필요 (' + execNum(hData.action_count) + ')', 'Action (' + execNum(hData.action_count) + ')')],
   ['info', execT('단순 안내 (' + execNum(hData.info_count) + ')', 'Info (' + execNum(hData.info_count) + ')')],
   ['silent', execT('무음 루틴 (' + execNum(hData.silent_routine_count) + ')', 'Silent (' + execNum(hData.silent_routine_count) + ')')],
  ];
  for (const [k, lbl] of kindOpts) {
   chipRow.append(execBtn('exec-dw-chip', lbl, () => {
    hSt.kind = k;
    execDwSyncHistory('replace');
    void loadExecHumanUnread({ offset: 0 });
   }, { 'data-human-kind': k, 'aria-pressed': String(hSt.kind === k) }));
  }
  if (hSt.roomId) {
   chipRow.append(execBtn('exec-dw-chip is-active', execT('방 필터 해제: ' + hSt.roomId + ' ×', 'Clear room: ' + hSt.roomId + ' ×'), () => {
    hSt.roomId = '';
    execDwSyncHistory('replace');
    void loadExecHumanUnread({ offset: 0 });
   }, { 'data-clear-room-filter': '1' }));
  }
  if (hSt.ageBucket) {
   const aLbl = typeof execV4cAgeBucketLabel === 'function' ? execV4cAgeBucketLabel(hSt.ageBucket) : hSt.ageBucket;
   const refTime = hSt.ageAsOf ? execDwFormatKstHms(hSt.ageAsOf) : '';
   const chipTxt = refTime
    ? execT('경과: ' + aLbl + ' (' + refTime + ' 기준) ×', 'Age: ' + aLbl + ' (as of ' + refTime + ') ×')
    : execT('경과: ' + aLbl + ' ×', 'Age: ' + aLbl + ' ×');
   chipRow.append(execBtn('exec-dw-chip is-active', chipTxt, () => {
    hSt.ageBucket = '';
    hSt.ageAsOf = '';
    hSt.expectedBucketCount = null;
    execDwSyncHistory('replace');
    void loadExecHumanUnread({ offset: 0 });
   }, { 'data-clear-age-bucket': hSt.ageBucket }));
  }
 } else if (tab === 'bot') {
  const bData = bSt.data || {};
  const rCounts = (bData.reconciliation && bData.reconciliation.counts) || bData.counts || {};
  const actCnt = execNum(rCounts.actionable_pending != null ? rCounts.actionable_pending : bData.online_bot_stuck_total);
  const offCnt = execNum(rCounts.offline_waiting != null ? rCounts.offline_waiting : bData.offline_bot_queued_total);
  const unkCnt = execNum(rCounts.delivery_ack_unknown);
  const resCnt = execNum(rCounts.resolved_or_informational);
  const curBotFilter = bSt.statusFilter === 'online' ? 'actionable_pending' : (bSt.statusFilter === 'offline' ? 'offline_waiting' : (bSt.statusFilter || 'all'));
  for (const [sKey, lbl] of [
   ['actionable_pending', execT('조치 필요 (' + actCnt + ')', 'Actionable (' + actCnt + ')')],
   ['offline_waiting', execT('오프라인 (' + offCnt + ')', 'Offline (' + offCnt + ')')],
   ['delivery_ack_unknown', execT('확인 불명 (' + unkCnt + ')', 'ACK Unknown (' + unkCnt + ')')],
   ['resolved_or_informational', execT('종결·참고 (' + resCnt + ')', 'Resolved/Info (' + resCnt + ')')],
   ['all', execT('전체 (' + botServerTotal + ')', 'All (' + botServerTotal + ')')],
  ]) {
   chipRow.append(execBtn('exec-dw-chip', lbl, () => {
    bSt.statusFilter = sKey;
    bSt.focusMessageId = null;
    execDwSyncHistory('replace');
    void loadExecBotDelivery({ offset: 0, orphanOffset: bSt.orphanOffset });
   }, { 'data-bot-status': sKey, 'data-bot-class': sKey, 'aria-pressed': String(curBotFilter === sKey) }));
  }
  if (bSt.botId) {
   chipRow.append(execBtn('exec-dw-chip is-active', execT('봇: ' + execPeerLabelById(bSt.botId) + ' ×', 'Bot: ' + execPeerLabelById(bSt.botId) + ' ×'), () => {
    bSt.botId = '';
    execDwSyncHistory('replace');
    void loadExecBotDelivery({ offset: 0, orphanOffset: bSt.orphanOffset });
   }, { 'data-clear-bot-filter': '1' }));
  }
  if (bSt.ageBucket) {
   const aLbl = typeof execV4cAgeBucketLabel === 'function' ? execV4cAgeBucketLabel(bSt.ageBucket) : bSt.ageBucket;
   const refTime = bSt.ageAsOf ? execDwFormatKstHms(bSt.ageAsOf) : '';
   const chipTxt = refTime
    ? execT('경과: ' + aLbl + ' (' + refTime + ' 기준) ×', 'Age: ' + aLbl + ' (as of ' + refTime + ') ×')
    : execT('경과: ' + aLbl + ' ×', 'Age: ' + aLbl + ' ×');
   chipRow.append(execBtn('exec-dw-chip is-active', chipTxt, () => {
    bSt.ageBucket = '';
    bSt.ageAsOf = '';
    bSt.expectedBucketCount = null;
    execDwSyncHistory('replace');
    void loadExecBotDelivery({ offset: 0, orphanOffset: bSt.orphanOffset });
   }, { 'data-clear-age-bucket': bSt.ageBucket }));
  }
 } else if (bSt.ageBucket) {
  const aLbl = typeof execV4cAgeBucketLabel === 'function' ? execV4cAgeBucketLabel(bSt.ageBucket) : bSt.ageBucket;
  const refTime = bSt.ageAsOf ? execDwFormatKstHms(bSt.ageAsOf) : '';
  const chipTxt = refTime
   ? execT('경과: ' + aLbl + ' (' + refTime + ' 기준) ×', 'Age: ' + aLbl + ' (as of ' + refTime + ') ×')
   : execT('경과: ' + aLbl + ' ×', 'Age: ' + aLbl + ' ×');
  chipRow.append(execBtn('exec-dw-chip is-active', chipTxt, () => {
   bSt.ageBucket = '';
   bSt.ageAsOf = '';
   bSt.expectedBucketCount = null;
   execDwSyncHistory('replace');
   void loadExecBotDelivery({ offset: bSt.offset, orphanOffset: 0 });
  }, { 'data-clear-age-bucket': bSt.ageBucket }));
 }
 cLeft.append(chipRow);

 const cRight = execEl('div', 'exec-dw-controls-right');
 const sortSeg = execEl('div', 'exec-seg');
 sortSeg.setAttribute('role', 'group');
 sortSeg.setAttribute('aria-label', execT('정렬 순서', 'Sort order'));
 for (const [dir, lbl] of [['newest', execT('최신 순', 'Newest')], ['oldest', execT('오래된 순', 'Oldest')]]) {
  sortSeg.append(execBtn('exec-seg-btn', lbl, () => {
   if (curSt.sortDir === dir) return;
   curSt.sortDir = dir;
   execDwSyncHistory('replace');
   if (tab === 'human') void loadExecHumanUnread({ offset: 0 });
   else void loadExecBotDelivery({ offset: 0, orphanOffset: 0 });
  }, { 'data-exec-sort': dir, 'aria-pressed': String(curSt.sortDir === dir) }));
 }
 cRight.append(sortSeg);

 if (tab === 'human') {
  const selCnt = hSt.selectedIds.size;
  const ackSelBtn = execBtn('exec-cta-btn', execT('선택 항목 확인 완료 (' + selCnt + ')', 'Ack Selected (' + selCnt + ')'), ev => {
   openExecConfirmModal('human_ack', { mode: 'message_ids', messageIds: [...hSt.selectedIds], count: hSt.selectedIds.size }, ev.currentTarget);
  }, { id: 'execHumanAckSelectedBtn' });
  ackSelBtn.disabled = selCnt === 0 || hSt.busy;
  cRight.append(ackSelBtn);
 }
 controls.append(cLeft, cRight);
 shell.append(controls);

 // Per-room or per-bot summary strip
 if (tab === 'human') {
  const byRoom = Array.isArray(hSt.data && hSt.data.by_room) ? hSt.data.by_room : [];
  if (byRoom.length) {
   const rmCard = execEl('section', 'exec-dw-card');
   rmCard.append(execEl('h2', 'exec-dw-card-title', execT('대화방별 미확인 요약 (' + byRoom.length + '방)', 'Unread by Room (' + byRoom.length + ')')));
   const grid = execEl('div', 'exec-dw-summary-grid');
   for (const rm of byRoom.slice(0, 8)) {
    const infoOnly = Math.max(0, execNum(rm.count) - execNum(rm.action_count));
    const item = execEl('div', 'exec-dw-summary-item' + (hSt.roomId === rm.room_id ? ' is-selected' : ''));
    const main = execEl('div', 'exec-dw-summary-main');
    const top = execEl('div', 'exec-dw-summary-top');
    top.append(execEl('span', 'exec-dw-summary-name', execStr(rm.room_name)), execEl('span', 'exec-tag is-amber', execNum(rm.count) + execT('건', '')));
    if (execNum(rm.action_count) > 0) top.append(execEl('span', 'exec-tag is-red', execT('확인 필요 ' + execNum(rm.action_count), 'Action ' + execNum(rm.action_count))));
    main.append(top, execEl('div', 'exec-dw-summary-meta', execStr(rm.room_id) + ' · ' + execFormatTimeShort(rm.latest_at)));
    const acts = execEl('div', 'exec-dw-summary-acts');
    acts.append(execBtn('exec-mini-btn', hSt.roomId === rm.room_id ? execT('필터 해제', 'All') : execT('필터', 'Filter'), () => {
     hSt.roomId = hSt.roomId === rm.room_id ? '' : rm.room_id;
     execDwSyncHistory('replace');
     void loadExecHumanUnread({ offset: 0 });
    }, { 'data-room-filter': execStr(rm.room_id) }));
    if (infoOnly > 0) {
     acts.append(execBtn('exec-mini-btn', execT('안내 확인 (' + infoOnly + ')', 'Ack Info (' + infoOnly + ')'), ev => {
      openExecConfirmModal('human_ack', { mode: 'room_id', roomId: rm.room_id, roomName: rm.room_name, scope: 'info_only', count: infoOnly }, ev.currentTarget);
     }, { 'data-ack-room-id': execStr(rm.room_id) }));
    }
    item.append(main, acts);
    grid.append(item);
   }
   rmCard.append(grid);
   shell.append(rmCard);
  }
 } else if (tab === 'bot') {
  const byBot = Array.isArray(bSt.data && bSt.data.by_bot) ? bSt.data.by_bot : [];
  if (byBot.length) {
   const bCard = execEl('section', 'exec-dw-card');
   bCard.append(execEl('h2', 'exec-dw-card-title', execT('봇별 전달 대기 현황 (' + byBot.length + '봇)', 'Pending Delivery by Bot (' + byBot.length + ')')));
   const grid = execEl('div', 'exec-dw-summary-grid');
   for (const bot of byBot) {
    const isOn = bot.status === 'online';
    const actBotCnt = execNum(bot.actionable_pending_count != null ? bot.actionable_pending_count : (isOn ? bot.count : 0));
    const offBotCnt = execNum(bot.offline_waiting_count != null ? bot.offline_waiting_count : (!isOn ? bot.count : 0));
    const unkBotCnt = execNum(bot.delivery_ack_unknown_count);
    const resBotCnt = execNum(bot.resolved_or_informational_count);
    const item = execEl('div', 'exec-dw-summary-item' + (bSt.botId === bot.bot_id ? ' is-selected' : ''));
    const main = execEl('div', 'exec-dw-summary-main');
    const top = execEl('div', 'exec-dw-summary-top');
    const countTone = actBotCnt > 0 ? 'is-red' : (offBotCnt > 0 ? 'is-amber' : '');
    top.append(
     execEl('span', 'exec-dw-summary-name', execStr(bot.bot_label || bot.bot_id)),
     execEl('span', 'exec-tag ' + (isOn ? 'is-teal' : ''), isOn ? execT('온라인', 'Online') : execT('오프라인', 'Offline')),
     execEl('span', 'exec-tag ' + countTone, execNum(bot.count) + execT('건', '')),
    );
    const parts = [];
    if (actBotCnt > 0) parts.push(execT('조치 ' + actBotCnt, 'Act ' + actBotCnt));
    if (offBotCnt > 0) parts.push(execT('오프 ' + offBotCnt, 'Off ' + offBotCnt));
    if (unkBotCnt > 0) parts.push(execT('확인불명 ' + unkBotCnt, 'Unk ' + unkBotCnt));
    if (resBotCnt > 0) parts.push(execT('종결·참고 ' + resBotCnt, 'Res ' + resBotCnt));
    const policyLine = [parts.join(' · '), execStr(bot.backend_error || bot.retry_policy_note).replace(/\u2014/g, '-')].filter(Boolean).join(' · ');
    main.append(top, execEl('div', 'exec-dw-summary-meta', policyLine));
    const acts = execEl('div', 'exec-dw-summary-acts');
    acts.append(
     execBtn('exec-mini-btn', bSt.botId === bot.bot_id ? execT('전체 보기', 'All') : execT('필터', 'Filter'), () => {
      bSt.botId = bSt.botId === bot.bot_id ? '' : bot.bot_id;
      execDwSyncHistory('replace');
      void loadExecBotDelivery({ offset: 0, orphanOffset: bSt.orphanOffset });
     }, { 'data-bot-msgs-id': execStr(bot.bot_id) }),
     execBtn('exec-cta-btn', execT('재전송 시도', 'Retry'), ev => {
      openExecConfirmModal('bot_retry', { botId: bot.bot_id, botLabel: bot.bot_label || bot.bot_id, count: execNum(bot.count), status: bot.status, policyNote: bot.retry_policy_note || '' }, ev.currentTarget);
     }, { 'data-retry-bot-id': execStr(bot.bot_id) }),
     execBtn('exec-mini-btn', execT('봇 관리', 'Inspect'), () => execInspectBotSafe(bot.bot_id), { 'data-inspect-bot-id': execStr(bot.bot_id) }),
    );
    item.append(main, acts);
    grid.append(item);
   }
   bCard.append(grid);
   shell.append(bCard);
  }
 }

 // Main Full-Width Table Card
 const tableCard = execEl('section', 'exec-dw-card');
 tableCard.dataset.execQueueTable = tab;
 if (tab === 'human') {
  const items = hSt.items;
  tableCard.setAttribute('aria-busy', hSt.loading ? 'true' : 'false');
  tableCard.append(execEl('h2', 'exec-dw-card-title', execT('사람 확인 대기 원문 목록', 'Human Unread Messages')));
  if (hSt.loading && !items.length) {
   tableCard.append(execEl('p', 'exec-empty-msg', execT('사람 대상 미확인 메시지를 불러오는 중…', 'Loading human unread messages…')));
  } else if (!items.length) {
   tableCard.append(execDwEmptyBox(execT('조건에 맞는 사람 확인 대기 메시지가 없습니다.', 'No human unread messages match this filter.')));
  } else {
   const wrap = execEl('div', 'exec-dw-table-wrap');
   const table = execEl('table', 'exec-dw-table');
   const thead = document.createElement('thead');
   const hr = document.createElement('tr');
   for (const [col, cls] of [
    ['', 'exec-dw-col-check'],
    ['#ID', 'exec-dw-col-id'],
    [execT('발신 → 수신', 'From → To'), 'exec-dw-col-route'],
    [execT('원문 & 분류', 'Message & Kind'), 'exec-dw-col-body'],
    [execT('원본 방 링크', 'Source Room'), 'exec-dw-col-room'],
    [execT('경과 시간 / 시각', 'Age / Sent'), 'exec-dw-col-age'],
    [execT('가능 조치', 'Actions'), 'exec-dw-col-acts'],
   ]) {
    const th = execEl('th', cls, col);
    th.scope = 'col';
    hr.append(th);
   }
   thead.append(hr);
   const tbody = document.createElement('tbody');
   for (const it of items) {
    const mid = Number(it.message_id);
    const rawRoom = execStr(it.room_id).trim();
    const effRoom = rawRoom || ('direct:' + execStr(it.from_id));
    const tr = document.createElement('tr');
    tr.dataset.execHumanMsgId = String(mid);
    const isFocusedHuman = (hSt.focusMessageId != null && Number(hSt.focusMessageId) === mid)
     || (hSt.autoFocusSingle && items.length === 1);
    if (isFocusedHuman) {
     tr.classList.add('is-focused-target');
     tr.dataset.execFocusedTarget = '1';
    }

    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = hSt.selectedIds.has(mid);
    cb.dataset.msgId = String(mid);
    cb.setAttribute('aria-label', execT('메시지 #' + mid + ' 선택', 'Select message #' + mid));
    cb.addEventListener('change', () => {
     if (cb.checked) hSt.selectedIds.add(mid); else hSt.selectedIds.delete(mid);
     renderExecDetailWorkspace();
    });

    const routeWrap = execEl('div', '');
    const rLine = execEl('div', 'exec-dw-route-line');
    rLine.append(execEl('span', '', execStr(it.from_label || it.from_id)), execEl('span', 'exec-dw-route-arrow', '→'), execEl('span', '', execT('대표 (사람)', 'Human')));
    routeWrap.append(rLine);

    const bodyWrap = execEl('div', '');
    bodyWrap.append(execEl('p', 'exec-dw-body-text', execStr(it.body || it.preview)));
    const tags = execEl('div', 'exec-dw-body-tags');
    tags.append(execEl('span', 'exec-tag ' + (it.requires_action ? 'is-red' : ''), it.requires_action ? execT('확인 필요', 'Action') : (it.is_silent_routine ? execT('무음 루틴', 'Silent') : execT('단순 안내', 'Info'))));
    if (it.action_reason) tags.append(execEl('span', 'exec-dw-route-meta', execStr(it.action_reason)));
    bodyWrap.append(tags);

    const roomBtn = execEl('button', 'exec-dw-room-link');
    roomBtn.type = 'button';
    roomBtn.dataset.openRoomId = effRoom;
    roomBtn.append(execEl('span', '', execStr(it.room_name || effRoom)), execEl('code', '', rawRoom || effRoom));
    roomBtn.addEventListener('click', () => execOpenRoomSafe(effRoom));

    const ageWrap = execEl('div', '');
    ageWrap.append(execEl('span', 'exec-dw-age-main', execFormatAgeSec(it.age_sec)), execEl('span', 'exec-dw-age-sub', execFormatTimeShort(it.sent_at || it.created_at)));

    const acts = execEl('div', 'exec-dw-row-acts');
    acts.append(
     execBtn('exec-mini-btn', execT('대화방/원문 열기', 'Open Room'), () => execOpenRoomAtMessageSafe(effRoom, mid), { 'data-open-room-id': effRoom }),
     execBtn('exec-cta-btn', execT('확인 완료', 'Mark Read'), ev => {
      openExecConfirmModal('human_ack', { mode: 'message_ids', messageIds: [mid], count: 1 }, ev.currentTarget);
     }, { 'data-ack-msg-id': String(mid) }),
    );

    tr.append(
     execDwCell(execT('선택', 'Select'), cb, 'exec-dw-col-check'),
     execDwCell('#ID', '#' + mid, 'exec-dw-col-id'),
     execDwCell(execT('발신 → 수신', 'From → To'), routeWrap, 'exec-dw-col-route'),
     execDwCell(execT('원문', 'Message'), bodyWrap, 'exec-dw-col-body'),
     execDwCell(execT('원본 방', 'Room'), roomBtn, 'exec-dw-col-room'),
     execDwCell(execT('경과 / 시각', 'Age'), ageWrap, 'exec-dw-col-age'),
     execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
    );
    tbody.append(tr);
   }
   table.append(thead, tbody);
   wrap.append(table);
   tableCard.append(wrap);
  }
  shell.append(tableCard);
  shell.append(execDwMakePaginationBar({
   total: hSt.total, offset: hSt.offset, count: items.length, limit: hSt.pageLimit, hasMore: hSt.hasMore, busy: hSt.loading,
   onPage: nextOff => { hSt.offset = nextOff; execDwSyncHistory('replace'); void loadExecHumanUnread({ offset: nextOff }); },
  }));
 } else if (tab === 'bot') {
  const items = bSt.items;
  tableCard.setAttribute('aria-busy', bSt.loading ? 'true' : 'false');
  tableCard.dataset.execBotMessagesScope = bSt.botId || 'all';
  tableCard.append(execEl('h2', 'exec-dw-card-title', execT((bSt.botId ? execPeerLabelById(bSt.botId) + ' 미전달 원문 목록' : '봇 전달 대기 원문 목록'), bSt.botId ? execPeerLabelById(bSt.botId) + ' Undelivered' : 'Bot Undelivered Messages')));
  if (bSt.loading && !items.length) {
   tableCard.append(execEl('p', 'exec-empty-msg', execT('봇 미전달 원문 목록을 불러오는 중…', 'Loading bot undelivered messages…')));
  } else if (!items.length) {
   tableCard.append(execDwEmptyBox(execT('조건에 맞는 봇 미전달 메시지가 없습니다.', 'No bot undelivered messages match this filter.')));
  } else {
   const wrap = execEl('div', 'exec-dw-table-wrap');
   const table = execEl('table', 'exec-dw-table');
   const thead = document.createElement('thead');
   const hr = document.createElement('tr');
   for (const [col, cls] of [
    ['#ID', 'exec-dw-col-id'],
    [execT('발신 → 수신', 'From → To'), 'exec-dw-col-route'],
    [execT('원문 & 원인/오류', 'Message & Error'), 'exec-dw-col-body'],
    [execT('원본 방 링크', 'Source Room'), 'exec-dw-col-room'],
    [execT('경과 시간 / 시각', 'Age / Sent'), 'exec-dw-col-age'],
    [execT('가능 조치', 'Actions'), 'exec-dw-col-acts'],
   ]) {
    const th = execEl('th', cls, col);
    th.scope = 'col';
    hr.append(th);
   }
   thead.append(hr);
   const tbody = document.createElement('tbody');
   const botInfoById = new Map((Array.isArray(bSt.data && bSt.data.by_bot) ? bSt.data.by_bot : []).map(b => [b.bot_id, b]));
   for (const msg of items) {
    const origRoom = execStr(msg.room_id).trim();
    const targetRoom = origRoom || ('direct:' + execStr(msg.to_id));
    const isOn = msg.status === 'online';
    const bMeta = botInfoById.get(msg.to_id);
    const rCls = execStr(msg.reconciliation_class || (isOn ? 'actionable_pending' : 'offline_waiting'));
    const rTone = rCls === 'actionable_pending' ? 'is-red' : (rCls === 'offline_waiting' ? 'is-amber' : '');
    const rLabel = execStr(msg.reconciliation_label) || (
     rCls === 'actionable_pending' ? execT('실제 조치 대기', 'Actionable')
     : rCls === 'offline_waiting' ? execT('오프라인 대기', 'Offline')
     : rCls === 'delivery_ack_unknown' ? execT('전달 확인 불명', 'ACK Unknown')
     : execT('이미 종결·참고', 'Resolved/Info')
    );
    const tr = document.createElement('tr');
    tr.dataset.execBotMsgId = String(msg.message_id);
    tr.dataset.reconciliationClass = rCls;
    const isFocusedBot = (bSt.focusMessageId != null && Number(bSt.focusMessageId) === Number(msg.message_id))
     || (bSt.autoFocusSingle && items.length === 1);
    if (isFocusedBot) {
     tr.classList.add('is-focused-target');
     tr.dataset.execFocusedTarget = '1';
    }

    const routeWrap = execEl('div', '');
    const rLine = execEl('div', 'exec-dw-route-line');
    rLine.append(execEl('span', '', execStr(msg.from_label || msg.from_id)), execEl('span', 'exec-dw-route-arrow', '→'), execEl('span', '', execStr(msg.to_label || msg.to_id)));
    const rMeta = execEl('div', 'exec-dw-route-meta');
    rMeta.append(execEl('span', 'exec-tag ' + rTone, rLabel));
    routeWrap.append(rLine, rMeta);

    const bodyWrap = execEl('div', '');
    bodyWrap.append(execEl('p', 'exec-dw-body-text', execStr(msg.body || msg.preview)));
    if (msg.reconciliation_detail) {
     bodyWrap.append(execEl('div', 'exec-dw-route-meta', execStr(msg.reconciliation_detail)));
    }
    if (msg.error) bodyWrap.append(execEl('div', 'exec-dw-err-note', execT('오류: ', 'Error: ') + execStr(msg.error)));

    const roomBtn = execEl('button', 'exec-dw-room-link');
    roomBtn.type = 'button';
    roomBtn.dataset.openRoomId = targetRoom;
    roomBtn.append(execEl('span', '', origRoom ? execStr(msg.room_name || origRoom) : execT('1:1 폴백', 'Direct fallback')), execEl('code', '', origRoom || targetRoom));
    roomBtn.addEventListener('click', () => execOpenRoomAtMessageSafe(targetRoom, msg.message_id));

    const ageWrap = execEl('div', '');
    ageWrap.append(execEl('span', 'exec-dw-age-main', execFormatAgeSec(msg.age_sec)), execEl('span', 'exec-dw-age-sub', execFormatTimeShort(msg.sent_at || msg.created_at)));

    const acts = execEl('div', 'exec-dw-row-acts');
    acts.append(
     execBtn('exec-mini-btn', execT('대화방/원문 열기', 'Open Room'), () => execOpenRoomAtMessageSafe(targetRoom, msg.message_id), { 'data-open-room-id': targetRoom }),
     execBtn('exec-cta-btn', execT('재전송 시도', 'Retry'), ev => {
      openExecConfirmModal('bot_retry', {
       botId: msg.to_id,
       botLabel: execStr(msg.to_label || msg.to_id),
       count: bMeta ? execNum(bMeta.count) : 1,
       status: msg.status,
       policyNote: bMeta ? execStr(bMeta.retry_policy_note) : '',
      }, ev.currentTarget);
     }, { 'data-retry-bot-id': execStr(msg.to_id) }),
     execBtn('exec-mini-btn', execT('봇 관리', 'Bot Manager'), () => execInspectBotSafe(msg.to_id), { 'data-inspect-bot-id': execStr(msg.to_id) }),
    );

    tr.append(
     execDwCell('#ID', '#' + msg.message_id, 'exec-dw-col-id'),
     execDwCell(execT('발신 → 수신', 'From → To'), routeWrap, 'exec-dw-col-route'),
     execDwCell(execT('원문 & 오류', 'Message'), bodyWrap, 'exec-dw-col-body'),
     execDwCell(execT('원본 방', 'Room'), roomBtn, 'exec-dw-col-room'),
     execDwCell(execT('경과 / 시각', 'Age'), ageWrap, 'exec-dw-col-age'),
     execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
    );
    tbody.append(tr);
   }
   table.append(thead, tbody);
   wrap.append(table);
   tableCard.append(wrap);
  }
  shell.append(tableCard);
  shell.append(execDwMakePaginationBar({
   total: bSt.filteredTotal, offset: bSt.offset, count: items.length, limit: bSt.pageLimit, hasMore: bSt.hasMore, busy: bSt.loading,
   onPage: nextOff => { bSt.offset = nextOff; execDwSyncHistory('replace'); void loadExecBotDelivery({ offset: nextOff, orphanOffset: bSt.orphanOffset }); },
  }));

  // Recoverable Quarantine Buffer Card (shown whenever quarantined non-critical items exist)
  const qItems = Array.isArray(bSt.quarantined) ? bSt.quarantined : [];
  const qTotal = execNum(bSt.quarantinedTotal || (bSt.data && bSt.data.quarantined_total));
  if (qTotal > 0 || qItems.length > 0) {
   const qCard = execEl('section', 'exec-dw-card');
   qCard.id = 'execBotQuarantineSection';
   qCard.dataset.execQuarantineCount = String(qTotal);
   const qHead = execEl('div', 'exec-dw-controls');
   const qHeadLeft = execEl('div', '');
   qHeadLeft.append(
    execEl('h2', 'exec-dw-card-title', execT('비핵심 아웃박스 격리 보관함 (' + qTotal + '건 · 복구 가능)', 'Quarantined Non-Critical Outbox (' + qTotal + ' · Recoverable)')),
    execEl('p', 'exec-dw-card-sub', execT('delivered=0 상태로 보관되며 원문은 보존됩니다. 복구 시 즉시 활성 전달 큐로 돌아갑니다.', 'Held with delivered=0 and full text preserved. Restore returns items to active delivery queue.')),
   );
   const qHeadActs = execEl('div', 'exec-dw-row-acts');
   const restoreAllBtn = execBtn('exec-cta-btn', execT('전체 복구', 'Restore all'), ev => {
    openExecConfirmModal('quarantine_restore', { mode: 'all', count: qTotal }, ev.currentTarget);
   }, { id: 'execQuarantineRestoreAllBtn', 'data-restore-all-quarantine': '1' });
   restoreAllBtn.disabled = qTotal === 0 || bSt.busy;
   const dismissAllQBtn = execBtn('exec-mini-btn', execT('전체 취소', 'Dismiss all'), ev => {
    openExecConfirmModal('quarantine_dismiss', { mode: 'all', count: qTotal }, ev.currentTarget);
   }, { id: 'execQuarantineDismissAllBtn', 'data-dismiss-all-quarantine': '1' });
   dismissAllQBtn.disabled = qTotal === 0 || bSt.busy;
   qHeadActs.append(restoreAllBtn, dismissAllQBtn);
   qHead.append(qHeadLeft, qHeadActs);
   qCard.append(qHead);

   if (qItems.length > 0) {
    const qWrap = execEl('div', 'exec-dw-table-wrap');
    const qTable = execEl('table', 'exec-dw-table');
    const qThead = document.createElement('thead');
    const qHr = document.createElement('tr');
    for (const [col, cls] of [
     ['#ID', 'exec-dw-col-id'],
     [execT('발신 → 봇 / 사유', 'From → Bot / Reason'), 'exec-dw-col-route'],
     [execT('원문', 'Message'), 'exec-dw-col-body'],
     [execT('원본 방', 'Source Room'), 'exec-dw-col-room'],
     [execT('경과 / 시각', 'Age / Sent'), 'exec-dw-col-age'],
     [execT('복구 / 취소', 'Actions'), 'exec-dw-col-acts'],
    ]) {
     const th = execEl('th', cls, col);
     th.scope = 'col';
     qHr.append(th);
    }
    qThead.append(qHr);
    const qTbody = document.createElement('tbody');
    for (const qm of qItems) {
     const qRoom = execStr(qm.room_id).trim();
     const targetRoom = qRoom || ('direct:' + execStr(qm.bot_id || qm.to_id));
     const tr = document.createElement('tr');
     tr.dataset.execQuarantinedMsgId = String(qm.message_id);

     const routeWrap = execEl('div', '');
     const rLine = execEl('div', 'exec-dw-route-line');
     rLine.append(
      execEl('span', '', execStr(qm.from_label || qm.from_id)),
      execEl('span', 'exec-dw-route-arrow', '→'),
      execEl('span', '', execStr(qm.to_label || qm.bot_id || qm.to_id)),
     );
     const rMeta = execEl('div', 'exec-dw-route-meta');
     const reasonLbl = qm.reason === 'expired'
      ? execT('TTL 만료 격리', 'Expired Quarantine')
      : execT('초과 격리', 'Overflow Quarantine');
     rMeta.append(execEl('span', 'exec-tag is-amber', reasonLbl));
     routeWrap.append(rLine, rMeta);

     const roomBtn = execEl('button', 'exec-dw-room-link');
     roomBtn.type = 'button';
     roomBtn.dataset.openRoomId = targetRoom;
     roomBtn.append(execEl('span', '', execStr(qm.room_name || targetRoom)), execEl('code', '', qRoom || targetRoom));
     roomBtn.addEventListener('click', () => execOpenRoomSafe(targetRoom));

     const ageWrap = execEl('div', '');
     ageWrap.append(execEl('span', 'exec-dw-age-main', execFormatAgeSec(qm.age_sec)), execEl('span', 'exec-dw-age-sub', execFormatTimeShort(qm.sent_at || qm.created_at)));

     const acts = execEl('div', 'exec-dw-row-acts');
     const restoreBtn = execBtn('exec-cta-btn', execT('복구', 'Restore'), ev => {
      openExecConfirmModal('quarantine_restore', { mode: 'ids', ids: [Number(qm.message_id)], count: 1 }, ev.currentTarget);
     }, { 'data-restore-quarantine-id': String(qm.message_id) });
     restoreBtn.disabled = bSt.busy;
     const dismissBtn = execBtn('exec-mini-btn', execT('취소', 'Dismiss'), ev => {
      openExecConfirmModal('quarantine_dismiss', { mode: 'ids', ids: [Number(qm.message_id)], count: 1 }, ev.currentTarget);
     }, { 'data-dismiss-quarantine-id': String(qm.message_id) });
     dismissBtn.disabled = bSt.busy;
     acts.append(restoreBtn, dismissBtn);

     tr.append(
      execDwCell('#ID', '#' + qm.message_id, 'exec-dw-col-id'),
      execDwCell(execT('발신 → 봇', 'From → Bot'), routeWrap, 'exec-dw-col-route'),
      execDwCell(execT('원문', 'Message'), execEl('p', 'exec-dw-body-text', execStr(qm.body || qm.preview)), 'exec-dw-col-body'),
      execDwCell(execT('원본 방', 'Room'), roomBtn, 'exec-dw-col-room'),
      execDwCell(execT('경과 / 시각', 'Age'), ageWrap, 'exec-dw-col-age'),
      execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
     );
     qTbody.append(tr);
    }
    qTable.append(qThead, qTbody);
    qWrap.append(qTable);
    qCard.append(qWrap);
   }
   shell.append(qCard);
  }
 } else {
  const orphans = bSt.orphans;
  const oTotal = execNum(bSt.orphanFilteredTotal != null ? bSt.orphanFilteredTotal : bSt.orphanTotal);
  tableCard.setAttribute('aria-busy', bSt.loading || bSt.orphanLoadingMore ? 'true' : 'false');
  tableCard.append(
   execEl('h2', 'exec-dw-card-title', execT('레거시 · 미등록 대상 미전달 목록', 'Legacy / Unregistered Target Undelivered')),
   execEl('p', 'exec-dw-card-sub', execT('dashboard 가상 대상이나 삭제된 봇으로 남아 있는 미전달 항목입니다. 정상 봇 전달 대기 큐와 엄격히 분리 집계됩니다.', 'Undelivered messages targeting dashboard or unregistered peers. Strictly separated from active bot delivery counts.')),
  );
  if ((bSt.loading || bSt.orphanLoadingMore) && !orphans.length) {
   tableCard.append(execEl('p', 'exec-empty-msg', execT('레거시 고아 목록을 불러오는 중…', 'Loading legacy orphan queue…')));
  } else if (!orphans.length) {
   tableCard.append(execDwEmptyBox(execT('표시할 레거시 · 미등록 대상 항목이 없습니다.', 'No legacy or orphan undelivered messages found.')));
  } else {
   const wrap = execEl('div', 'exec-dw-table-wrap');
   const table = execEl('table', 'exec-dw-table');
   const thead = document.createElement('thead');
   const hr = document.createElement('tr');
   for (const [col, cls] of [
    ['#ID', 'exec-dw-col-id'],
    [execT('발신 → 미등록 대상', 'From → Target'), 'exec-dw-col-route'],
    [execT('원문', 'Message'), 'exec-dw-col-body'],
    [execT('원본 방 링크', 'Source Room'), 'exec-dw-col-room'],
    [execT('경과 시간 / 시각', 'Age / Sent'), 'exec-dw-col-age'],
    [execT('가능 조치', 'Actions'), 'exec-dw-col-acts'],
   ]) {
    const th = execEl('th', cls, col);
    th.scope = 'col';
    hr.append(th);
   }
   thead.append(hr);
   const tbody = document.createElement('tbody');
   for (const orp of orphans) {
    const oRoom = execStr(orp.room_id).trim();
    const tr = document.createElement('tr');
    tr.dataset.execOrphanMsgId = String(orp.message_id);

    const routeWrap = execEl('div', '');
    const rLine = execEl('div', 'exec-dw-route-line');
    rLine.append(execEl('span', '', execStr(orp.from_label || orp.from_id)), execEl('span', 'exec-dw-route-arrow', '→'), execEl('span', '', execStr(orp.to_id)));
    routeWrap.append(rLine, execEl('div', 'exec-dw-route-meta', execT('미등록 대상', 'Unregistered target')));

    const roomNode = oRoom
     ? (() => {
        const rb = execEl('button', 'exec-dw-room-link');
        rb.type = 'button';
        rb.dataset.openRoomId = oRoom;
        rb.append(execEl('span', '', execStr(orp.room_name || oRoom)), execEl('code', '', oRoom));
        rb.addEventListener('click', () => execOpenRoomSafe(oRoom));
        return rb;
       })()
     : execEl('span', 'exec-dw-route-meta', execT('원본 방 없음', 'No room_id'));

    const ageWrap = execEl('div', '');
    ageWrap.append(execEl('span', 'exec-dw-age-main', execFormatAgeSec(orp.age_sec)), execEl('span', 'exec-dw-age-sub', execFormatTimeShort(orp.sent_at || orp.created_at)));

    const acts = execEl('div', 'exec-dw-row-acts');
    if (oRoom) acts.append(execBtn('exec-mini-btn', execT('대화방/원문 열기', 'Open Room'), () => execOpenRoomAtMessageSafe(oRoom, orp.message_id), { 'data-open-room-id': oRoom }));
    const dismissBtn = execBtn('exec-cta-btn', execT('정리', 'Dismiss'), ev => {
     openExecConfirmModal('orphan_dismiss', {
      mode: 'ids',
      ids: [Number(orp.message_id)],
      count: 1,
      targetId: execStr(orp.to_id),
     }, ev.currentTarget);
    }, { 'data-dismiss-orphan-id': String(orp.message_id) });
    dismissBtn.disabled = bSt.busy;
    acts.append(dismissBtn);

    tr.append(
     execDwCell('#ID', '#' + orp.message_id, 'exec-dw-col-id'),
     execDwCell(execT('발신 → 대상', 'From → Target'), routeWrap, 'exec-dw-col-route'),
     execDwCell(execT('원문', 'Message'), execEl('p', 'exec-dw-body-text', execStr(orp.body || orp.preview)), 'exec-dw-col-body'),
     execDwCell(execT('원본 방', 'Room'), roomNode, 'exec-dw-col-room'),
     execDwCell(execT('경과 / 시각', 'Age'), ageWrap, 'exec-dw-col-age'),
     execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
    );
    tbody.append(tr);
   }
   table.append(thead, tbody);
   wrap.append(table);
   tableCard.append(wrap);
  }
  shell.append(tableCard);
  shell.append(execDwMakePaginationBar({
   total: oTotal, offset: bSt.orphanOffset, count: orphans.length, limit: bSt.orphanPageLimit, hasMore: bSt.orphanHasMore, busy: bSt.loading || bSt.orphanLoadingMore,
   onPage: nextOff => { bSt.orphanOffset = nextOff; execDwSyncHistory('replace'); void loadMoreExecOrphans({ offset: nextOff }); },
  }));
 }

 host.replaceChildren(topBar, shell);
}

