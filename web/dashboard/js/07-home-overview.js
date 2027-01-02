// --- Wave 1 (#460): Executive Overview Home, Queue Popover, Status Pill Toggles & Slim Chrome ---
// Modular home surface defaulting to `홈/개요` (body.overview-mode) with 1-click
// switch to Topology, clickable status filter pills, explainable queue breakdown
// popover, topology help popover, healthy-collapsed connection banner, and
// on-demand board toolbar panels.
// Note: This module loads before 10-topology-canvas-a.js; all references to later
// globals (displayed, filter, boardOpen, scheduleOpen, etc.) happen only inside
// runtime functions to avoid temporal dead zone issues.

var homeSurfaceMode = 'overview';
var overviewLastRenderSig = '';
var queuePopoverReturnFocus = null;
var queuePopoverAnchor = null;
var queuePopoverLastSig = '';
var topoHelpReturnFocus = null;
var connHealthForceOpen = false;
var boardQuickAddOpen = false;

function ovIsEn() {
 try { return String((document.documentElement || {}).lang || '').toLowerCase() === 'en'; } catch { return false; }
}
function ovT(ko, en) { return ovIsEn() ? en : ko; }
function ovText(v) { return v == null ? '' : String(v); }
function ovNum(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function ovEl(tag, cls, txt) {
 const node = document.createElement(tag);
 if (cls) node.className = cls;
 if (txt !== undefined && txt !== null) node.textContent = String(txt);
 return node;
}

function ovIsTodayIso(iso, nowMs) {
 const ms = Date.parse(ovText(iso));
 if (!Number.isFinite(ms)) return false;
 const d = new Date(ms);
 const n = new Date(Number.isFinite(nowMs) ? nowMs : Date.now());
 return d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
}

function ovFormatShortTime(iso) {
 const ms = Date.parse(ovText(iso));
 if (!Number.isFinite(ms)) return '';
 try {
  return new Date(ms).toLocaleTimeString(ovIsEn() ? 'en-US' : 'ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
 } catch { return ''; }
}

function ovPeerLabel(peer) {
 if (!peer) return '';
 if (typeof peerLabel === 'function') return peerLabel(peer);
 return ovText(peer.alias || peer.name || peer.id);
}

function ovPeerOnline(peer) {
 if (!peer) return false;
 if (typeof online === 'function') return online(peer);
 return peer.online === true || peer.status === 'online';
}

function ovPeerWorking(peer) {
 if (!peer) return false;
 if (typeof isPeerWorking === 'function') return isPeerWorking(peer);
 if (typeof peerActivity === 'function') {
  const st = peerActivity(peer).state;
  return st === 'working' || st === 'waiting';
 }
 return false;
}

function ovListPeers(snap) {
 if (snap && Array.isArray(snap.peers)) return snap.peers;
 return typeof peers === 'function' ? peers() : [];
}

function ovListBots(snap) {
 if (typeof botPeers === 'function' && (!snap || snap === (typeof displayed !== 'undefined' ? displayed : null))) {
  return botPeers();
 }
 return ovListPeers(snap).filter(p => p && p.role !== 'human' && p.kind !== 'human' && p.kind !== 'host');
}

function ovScheduleRows(snap) {
 const storeRows = typeof _scheduleStateStore !== 'undefined' && _scheduleStateStore && Array.isArray(_scheduleStateStore.schedules)
  ? _scheduleStateStore.schedules
  : [];
 if (storeRows.length) return storeRows;
 const summary = snap && snap.schedules_summary;
 if (summary && Array.isArray(summary.items)) return summary.items;
 if (summary && Array.isArray(summary.upcoming)) return summary.upcoming;
 return [];
}

// Pure model builder for the 4 Overview cards and Queue breakdown popover.
function computeOverviewModel(snap, opts) {
 const cfg = opts || {};
 const nowMs = Number.isFinite(cfg.nowMs) ? cfg.nowMs : Date.now();
 const en = typeof cfg.en === 'boolean' ? cfg.en : ovIsEn();
 const tr = (ko, eng) => (en ? eng : ko);
 const allPeers = ovListPeers(snap);
 const bots = ovListBots(snap);
 const tasks = snap && Array.isArray(snap.tasks) ? snap.tasks : [];
 const approvals = snap && Array.isArray(snap.approvals) ? snap.approvals : [];
 const schedules = Array.isArray(cfg.schedules) ? cfg.schedules : ovScheduleRows(snap);
 const stats = (snap && snap.stats && typeof snap.stats === 'object') ? snap.stats : {};
 const companyData = cfg.companyData !== undefined
  ? cfg.companyData
  : (typeof hubBotCompany !== 'undefined' && hubBotCompany && hubBotCompany.data ? hubBotCompany.data : null);

 // 1. Decisions needed now: pending approvals + review tasks + overdue/wake-limited schedules.
 const pendingApprovals = approvals.filter(a => a && String(a.status || 'pending').toLowerCase() === 'pending');
 const reviewTasks = tasks.filter(tk => tk && String(tk.status || '') === 'review');
 const attentionSchedules = schedules.filter(sc => {
  if (!sc) return false;
  const st = String(sc.status || 'pending').toLowerCase();
  if (st === 'done' || st === 'cancelled') return false;
  const atMs = Date.parse(ovText(sc.scheduled_at));
  const isOverdue = Number.isFinite(atMs) && atMs < nowMs;
  const wakeLimited = Boolean(ovText(sc.wakeup_skip_reason).trim());
  return isOverdue || wakeLimited;
 });

 const decisionItems = [];
 for (const ap of pendingApprovals) {
  const req = ovText(ap.requester_alias || ap.requester_id || tr('봇', 'Bot'));
  const summary = ovText(ap.summary || ap.reason || '').replace(/\s+/g, ' ').trim();
  decisionItems.push({
   key: 'ap:' + ovText(ap.id),
   kind: 'approval',
   badge: tr('승인 요청', 'Approval'),
   tone: 'warn',
   title: ovText(ap.title || ap.action || tr('승인 요청', 'Approval request')),
   detail: req + (summary ? ' · ' + summary : ''),
   actionLabel: tr('결정', 'Decide'),
   approval: ap,
  });
 }
 for (const tk of reviewTasks) {
  const assignee = Array.isArray(tk.assignees) && tk.assignees.length
   ? (typeof displayName === 'function' ? displayName(tk.assignees[0]) : ovText(tk.assignees[0]))
   : tr('허브봇', 'HubBot');
  const note = ovText(tk.latest_update || tk.description || '').replace(/\s+/g, ' ').trim();
  decisionItems.push({
   key: 'rev:' + ovText(tk.id),
   kind: 'review_task',
   badge: tr('확인 필요', 'Needs review'),
   tone: 'warn',
   title: '#' + ovText(tk.id) + ' ' + ovText(tk.title || tr('제목 없음', 'Untitled')),
   detail: assignee + (note ? ' · ' + note : ''),
   actionLabel: tr('확인 · 결정', 'Review'),
   taskId: Number(tk.id),
   task: tk,
  });
 }
 for (const sc of attentionSchedules) {
  const wakeSkip = ovText(sc.wakeup_skip_reason).trim();
  const reason = wakeSkip ? tr('깨우기 제한: ', 'Wake limit: ') + wakeSkip : tr('예정 시각 경과', 'Overdue schedule');
  const when = ovFormatShortTime(sc.scheduled_at);
  decisionItems.push({
   key: 'sched:' + ovText(sc.id),
   kind: 'schedule',
   badge: wakeSkip ? tr('막힘', 'Blocked') : tr('확인 필요', 'Needs review'),
   tone: 'warn',
   title: ovText(sc.title || tr('예정 일정', 'Scheduled item')),
   detail: (when ? when + ' · ' : '') + reason,
   actionLabel: tr('확인 · 결정', 'Review'),
   scheduleId: Number(sc.id),
   schedule: sc,
  });
 }

 // 2. Issues & bottlenecks: degraded/offline bots, overdue tasks, high-queue bots.
 const issueItems = [];
 for (const bot of bots) {
  const degraded = Boolean(bot.bridge_health && bot.bridge_health.degraded);
  const isOn = ovPeerOnline(bot);
  if (degraded) {
   issueItems.push({
    key: 'deg:' + bot.id,
    kind: 'bot',
    badge: tr('API 끊김', 'Degraded'),
    tone: 'danger',
    title: ovPeerLabel(bot),
    detail: ovText(bot.bridge_health && bot.bridge_health.reason) || tr('로컬 봇 API 점검 필요', 'Local bot API check needed'),
    actionLabel: tr('점검', 'Inspect'),
    peerId: bot.id,
   });
  } else if (!isOn) {
   issueItems.push({
    key: 'off:' + bot.id,
    kind: 'bot',
    badge: tr('오프라인', 'Offline'),
    tone: 'muted',
    title: ovPeerLabel(bot),
    detail: ovText(bot.role || bot.summary || tr('연결 끊김', 'Disconnected')),
    actionLabel: tr('봇 관리', 'Inspect'),
    peerId: bot.id,
   });
  }
 }
 for (const tk of tasks) {
  if (!tk || tk.status === 'done') continue;
  const dueIso = tk.due_at || tk.scheduled_at || '';
  const dueMs = Date.parse(ovText(dueIso));
  if (Number.isFinite(dueMs) && dueMs < nowMs) {
   issueItems.push({
    key: 'due:' + ovText(tk.id),
    kind: 'task',
    badge: tr('지연', 'Overdue'),
    tone: 'danger',
    title: '#' + ovText(tk.id) + ' ' + ovText(tk.title || tr('제목 없음', 'Untitled')),
    detail: tr('예정 시각 경과', 'Past due') + (ovFormatShortTime(dueIso) ? ' · ' + ovFormatShortTime(dueIso) : ''),
    actionLabel: tr('업무', 'Task'),
    taskId: Number(tk.id),
   });
  }
 }
 const queuedPeers = allPeers
  .map(p => ({ peer: p, count: ovNum(p.undelivered_count), online: ovPeerOnline(p), label: ovPeerLabel(p) }))
  .filter(entry => entry.count > 0)
  .sort((a, b) => (b.count - a.count) || a.label.localeCompare(b.label));
 for (const q of queuedPeers) {
  issueItems.push({
   key: 'qbot:' + q.peer.id,
   kind: 'queued_bot',
   badge: tr('대기 ' + q.count + '건', q.count + ' queued'),
   tone: 'warn',
   title: q.label,
   detail: q.online ? tr('온라인 · 미전달 메시지 대기', 'Online · waiting delivery') : tr('오프라인 · 연결 후 전달 대기', 'Offline · queued until online'),
   actionLabel: tr('대화', 'Chat'),
   peerId: q.peer.id,
  });
 }

 // 3. Today's progress & outcomes.
 const taskStats = typeof computeBoardAnalytics === 'function'
  ? computeBoardAnalytics(tasks, typeof displayName === 'function' ? displayName : (id => ovText(id)))
  : (() => {
     const counts = { queued: 0, in_progress: 0, review: 0, done: 0 };
     for (const tk of tasks) {
      const s = counts[tk && tk.status] !== undefined ? tk.status : 'queued';
      counts[s] += 1;
     }
     const total = tasks.length;
     return { ...counts, total, completionRate: total ? Math.round((counts.done / total) * 100) : 0 };
    })();
 const todayDoneCount = tasks.filter(tk => tk && tk.status === 'done' && ovIsTodayIso(tk.completed_at || tk.updated_at, nowMs)).length;
 const companyUnits = companyData && Array.isArray(companyData.units)
  ? companyData.units.filter(u => u && u.status !== 'paused').slice(0, 3).map(u => {
     const resultMeasures = (Array.isArray(u.measures) ? u.measures : []).filter(m => m && m.kind === 'result');
     const first = resultMeasures[0] || (Array.isArray(u.measures) ? u.measures[0] : null);
     let measureSummary = '';
     if (first) {
      const nowVal = first.now && first.now.value != null ? Number(first.now.value).toLocaleString() + ovText(first.unit_label || first.unit) : tr('미측정', 'N/A');
      const targetVal = first.target != null ? ' / ' + tr('목표 ', 'target ') + Number(first.target).toLocaleString() + ovText(first.unit_label || first.unit) : '';
      measureSummary = ovText(first.name) + ' ' + nowVal + targetVal;
     }
     return { id: u.id, name: ovText(u.name), goal: ovText(u.goal), measureSummary };
    })
  : [];

 // 4. Bots & queue status.
 const onlineBots = bots.filter(ovPeerOnline);
 const offlineBots = bots.filter(p => !ovPeerOnline(p));
 const workingBots = bots.filter(ovPeerWorking);
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 const workingCount = workingBots.length + (hb && hb.activity === 'working' ? 1 : 0);
 const peerQueuedSum = queuedPeers.reduce((sum, entry) => sum + entry.count, 0);
 const totalQueued = stats.messages_undelivered == null ? peerQueuedSum : ovNum(stats.messages_undelivered);
 const brokerExtraQueued = Math.max(0, totalQueued - peerQueuedSum);

 const botPreview = [...bots]
  .sort((a, b) => {
   const rank = p => (ovPeerWorking(p) ? 0 : ovPeerOnline(p) ? 1 : 2);
   return (rank(a) - rank(b)) || (ovNum(b.undelivered_count) - ovNum(a.undelivered_count)) || ovPeerLabel(a).localeCompare(ovPeerLabel(b));
  })
  .slice(0, 6)
  .map(p => ({
   id: p.id,
   label: ovPeerLabel(p),
   online: ovPeerOnline(p),
   working: ovPeerWorking(p),
   queued: ovNum(p.undelivered_count),
  }));

 return {
  decisions: { total: decisionItems.length, items: decisionItems.slice(0, 5), pendingApprovals: pendingApprovals.length, reviewTasks: reviewTasks.length, attentionSchedules: attentionSchedules.length },
  issues: { total: issueItems.length, items: issueItems.slice(0, 5) },
  progress: {
   todayDone: todayDoneCount,
   completionRate: ovNum(taskStats.completionRate),
   total: ovNum(taskStats.total),
   inProgress: ovNum(taskStats.in_progress),
   queued: ovNum(taskStats.queued),
   review: ovNum(taskStats.review),
   done: ovNum(taskStats.done),
   companyUnits,
  },
  bots: {
   online: onlineBots.length,
   working: workingCount,
   offline: offlineBots.length,
   queued: totalQueued,
   queuedBreakdown: queuedPeers,
   brokerExtraQueued,
   preview: botPreview,
  },
 };
}

function formatHomeWaitAge(min) {
 if (min === null || min === undefined || !Number.isFinite(Number(min))) return ovT('미측정', 'Unmeasured');
 const m = Math.max(0, Math.floor(Number(min)));
 if (m < 60) return ovT(m + '분', m + 'm');
 const h = Math.floor(m / 60);
 const rem = m % 60;
 return rem > 0 ? ovT(h + '시간 ' + rem + '분', h + 'h ' + rem + 'm') : ovT(h + '시간', h + 'h');
}

function formatHomeSyncKst(iso) {
 const ms = Date.parse(String(iso || ''));
 if (!Number.isFinite(ms)) return ovT('대기 중', 'Pending');
 try {
  return new Date(ms).toLocaleTimeString(ovIsEn() ? 'en-US' : 'ko-KR', {
   timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }) + ' KST';
 } catch {
  return String(iso).slice(11, 19);
 }
}

function syncHomeLiveOpsStrip(overrideData) {
 const host = $('homeLiveOpsStrip');
 if (!host) return;
 const isOverview = Boolean(document.body && document.body.classList.contains('overview-mode'));
 host.hidden = !isOverview;
 if (!isOverview) return;

 const execData = overrideData || (typeof execV4State !== 'undefined' && execV4State && execV4State.data) || null;
 const snap = typeof displayed !== 'undefined' ? displayed : null;
 const q = (execData && execData.kpis && execData.kpis.queues) || {};
 const opSnap = (execData && execData.operations && execData.operations.snapshot) || {};
 const hasLive = Boolean(execData && !execData._fallback);

 const humanAction = hasLive ? ovNum(q.human_action_total) : 0;
 const botActionable = hasLive ? ovNum(q.bot_actionable_pending_total != null ? q.bot_actionable_pending_total : q.bot_online_stuck_total) : 0;
 const botOffline = hasLive ? ovNum(q.bot_offline_waiting_total) : 0;
 const silentCnt = hasLive ? ovNum(q.human_silent_routine_total) : 0;
 const orphanCnt = hasLive ? ovNum(q.orphan_total) : 0;
 const oldestWait = hasLive && opSnap.oldest_wait ? opSnap.oldest_wait : null;
 const waitMin = hasLive && opSnap.oldest_pending_wait_min !== undefined ? opSnap.oldest_pending_wait_min : null;
 const waitSrc = hasLive ? String(opSnap.oldest_pending_wait_source || '') : '';
 const syncIso = (execData && execData.snapshot_at) || (snap && snap.ts) || '';

 const frag = document.createDocumentFragment();
 const makePill = (id, label, value, tone, ariaLabel, onClick, opts) => {
  const o = opts || {};
  const b = ovEl('button', 'home-strip-pill' + (tone ? ' ' + tone : ''));
  b.type = 'button';
  b.id = id;
  if (o.disabled) b.disabled = true;
  if (o.attrs) {
   for (const [k, v] of Object.entries(o.attrs)) {
    if (v !== undefined && v !== null && v !== '') b.setAttribute(k, String(v));
   }
  }
  b.setAttribute('aria-label', ariaLabel);
  b.append(ovEl('span', '', label), ovEl('strong', '', String(value)));
  b.addEventListener('click', ev => { if (!b.disabled) onClick(ev.currentTarget); });
  return b;
 };

 frag.append(
  makePill(
   'homeStripHumanAction',
   ovT('확인 필요', 'Action needed'),
   ovT(humanAction + '건', String(humanAction)),
   humanAction > 0 ? 'is-warn' : 'is-teal',
   ovT('사람 확인 필요 ' + humanAction + '건 큐 열기', 'Open human action queue: ' + humanAction),
   trig => { if (typeof openExecHumanUnreadDrawer === 'function') openExecHumanUnreadDrawer({ kind: 'action', autoFocusSingle: humanAction === 1 }, trig); },
   { disabled: humanAction === 0 },
  ),
  makePill(
   'homeStripBotStuck',
   ovT('봇 조치 대기', 'Bot action'),
   ovT(botActionable + '건', String(botActionable)),
   botActionable > 0 ? 'is-danger' : '',
   ovT('실제 조치 대기 봇 메시지 ' + botActionable + '건 큐 열기', 'Open actionable bot delivery queue: ' + botActionable),
   trig => { if (typeof openExecBotDeliveryDrawer === 'function') openExecBotDeliveryDrawer({ status: 'actionable_pending', autoFocusSingle: botActionable === 1 }, trig); },
   { disabled: botActionable === 0, attrs: { 'data-bot-actionable-count': String(botActionable) } },
  ),
 );

 if (botOffline > 0) {
  frag.append(
   makePill(
    'homeStripBotOffline',
    ovT('오프라인 대기', 'Offline wait'),
    ovT(botOffline + '건', String(botOffline)),
    'is-warn',
    ovT('오프라인 봇 전달 대기 ' + botOffline + '건 보기', 'Inspect ' + botOffline + ' offline bot waiting messages'),
    trig => { if (typeof openExecBotDeliveryDrawer === 'function') openExecBotDeliveryDrawer({ status: 'offline_waiting', autoFocusSingle: botOffline === 1 }, trig); },
   ),
  );
 }

 if (silentCnt > 0) {
  frag.append(
   makePill(
    'homeStripSilentRoutine',
    ovT('무음 루틴', 'Silent routines'),
    ovT(silentCnt + '건', String(silentCnt)),
    '',
    ovT('무음 루틴 로그 ' + silentCnt + '건 별도 보기', 'Inspect ' + silentCnt + ' silent routine logs'),
    trig => { if (typeof openExecHumanUnreadDrawer === 'function') openExecHumanUnreadDrawer({ kind: 'silent', autoFocusSingle: silentCnt === 1 }, trig); },
   ),
  );
 }

 if (orphanCnt > 0) {
  frag.append(
   makePill(
    'homeStripOrphans',
    ovT('레거시 고아', 'Legacy orphans'),
    ovT(orphanCnt + '건', String(orphanCnt)),
    '',
    ovT('레거시 미등록 대상 ' + orphanCnt + '건 보기', 'Inspect ' + orphanCnt + ' legacy orphan items'),
    trig => { if (typeof openExecBotDeliveryDrawer === 'function') openExecBotDeliveryDrawer({ focusOrphans: true }, trig); },
   ),
  );
 }

 const waitLabel = oldestWait ? formatHomeWaitAge(waitMin) : ovT('없음', 'None');
 const hasOldestTarget = Boolean(oldestWait || (waitSrc && waitMin != null && waitMin > 0));
 frag.append(
  makePill(
   'homeStripOldestWait',
   ovT('최장 대기', 'Oldest wait'),
   waitLabel,
   hasOldestTarget && waitMin != null && waitMin >= 30 ? 'is-warn' : '',
   hasOldestTarget
    ? ovT('최장 미처리 대기 ' + waitLabel + ' 해당 항목 바로 열기', 'Open exact oldest waiting item: ' + waitLabel)
    : ovT('현재 최장 대기 항목 없음', 'No pending wait items'),
   trig => {
    if (oldestWait && typeof execOpenOldestWaitTarget === 'function') {
     void execOpenOldestWaitTarget(oldestWait, trig);
     return;
    }
    if (waitSrc === 'bot_stuck' && typeof openExecBotDeliveryDrawer === 'function') openExecBotDeliveryDrawer({ status: 'actionable_pending' }, trig);
    else if (waitSrc === 'human_action' && typeof openExecHumanUnreadDrawer === 'function') openExecHumanUnreadDrawer({ kind: 'action' }, trig);
    else if (typeof openExecDecisionList === 'function') openExecDecisionList({ lane: 'ceo', dedup: true, status: 'open' }, trig);
   },
   {
    disabled: !hasOldestTarget,
    attrs: oldestWait ? {
     'data-oldest-wait-kind': oldestWait.source_kind || '',
     'data-oldest-wait-id': oldestWait.source_id || '',
     'data-oldest-wait-decision-id': oldestWait.decision_id || '',
     'data-oldest-wait-msg-id': oldestWait.message_id != null ? String(oldestWait.message_id) : '',
    } : undefined,
   },
  ),
 );

 const syncEl = ovEl('span', 'home-strip-sync', ovT('동기화 ', 'Synced ') + formatHomeSyncKst(syncIso));
 syncEl.id = 'homeStripSyncTime';
 frag.append(syncEl);
 host.replaceChildren(frag);
}

function syncHomeSurfaceNav() {
 const inBoard = document.body && document.body.classList.contains('board-mode');
 const inSched = document.body && document.body.classList.contains('schedule-mode');
 const inDetail = !inBoard && !inSched && Boolean(typeof execDetailState !== 'undefined' && execDetailState && execDetailState.open);
 const onHome = !inBoard && !inSched && !inDetail;
 const isOverview = onHome && homeSurfaceMode === 'overview';
 const isTopology = onHome && homeSurfaceMode === 'topology';
 if (document.body) {
  document.body.classList.toggle('overview-mode', isOverview);
  document.body.classList.toggle('exec-detail-mode', inDetail);
 }
 const detailEl = $('execDetailSpace');
 if (detailEl) detailEl.hidden = !inDetail;
 const ovBtn = $('homeViewOverviewBtn');
 const topoBtn = $('homeViewTopologyBtn');
 if (ovBtn) ovBtn.setAttribute('aria-pressed', String(isOverview));
 if (topoBtn) topoBtn.setAttribute('aria-pressed', String(isTopology));
 // Topology-only view switches MUST be hidden outside Topology view.
 const topoSwitches = $('topoViewSwitches') || (document.querySelector ? document.querySelector('#instrumentsBar .switches') : null);
 if (topoSwitches) topoSwitches.hidden = !isTopology;
 const instBar = $('instrumentsBar');
 if (instBar && typeof instBar.querySelector === 'function') {
  const dialEl = instBar.querySelector('.dial');
  const deliveryEl = instBar.querySelector('.delivery');
  if (dialEl) dialEl.hidden = isOverview || inDetail;
  if (deliveryEl) deliveryEl.hidden = isOverview || inDetail;
 }
 syncHomeLiveOpsStrip();
}

function setHomeSurface(mode, opts) {
 const next = mode === 'topology' ? 'topology' : 'overview';
 homeSurfaceMode = next;
 const options = opts || {};
 if (typeof execDetailState !== 'undefined' && execDetailState && execDetailState.open && typeof closeExecDetailWorkspace === 'function') {
  closeExecDetailWorkspace({
   restoreHome: next === 'overview',
   syncHistory: options.pushUrl !== false ? 'replace' : 'none',
   restoreFocus: false,
   skipSurfaceSync: true,
  });
 }
 if (options.leaveSubModes !== false) {
  if (typeof boardOpen !== 'undefined' && boardOpen && typeof setBoardMode === 'function') setBoardMode(false, options.pushUrl !== false);
  if (typeof scheduleOpen !== 'undefined' && scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, options.pushUrl !== false);
 }
 syncHomeSurfaceNav();
 if (next === 'overview') {
  renderHomeOverview(true);
 } else {
  requestAnimationFrame(() => {
   if (typeof renderTopology === 'function') renderTopology();
   if (typeof atFit !== 'undefined' && atFit && typeof topologyBounds !== 'undefined' && topologyBounds && typeof fitCameraForBounds === 'function' && typeof applyCamera === 'function') {
    camera = fitCameraForBounds(topologyBounds, topologySize);
    fitRefWidth = camera.w;
    applyCamera();
   }
  });
 }
}

function ovBuildItemList(items, onAction, emptyText, emptyCtaLabel, onEmptyCta) {
 if (!items.length) {
  const empty = ovEl('div', 'ov-empty');
  empty.append(ovEl('p', 'ov-empty-msg', emptyText));
  if (emptyCtaLabel && onEmptyCta) {
   const cta = ovEl('button', 'ov-empty-cta', emptyCtaLabel);
   cta.type = 'button';
   cta.addEventListener('click', onEmptyCta);
   empty.append(cta);
  }
  return empty;
 }
 const list = ovEl('ul', 'ov-list');
 for (const item of items) {
  const li = ovEl('li', 'ov-item');
  const main = ovEl('div', 'ov-item-main');
  const top = ovEl('div', 'ov-item-top');
  top.append(
   ovEl('span', 'ov-pill is-' + (item.tone || 'muted'), item.badge),
   ovEl('span', 'ov-item-title', item.title),
  );
  main.append(top);
  if (item.detail) main.append(ovEl('p', 'ov-item-detail', item.detail));
  const btn = ovEl('button', 'ov-item-act', item.actionLabel);
  btn.type = 'button';
  btn.dataset.ovKey = item.key;
  btn.setAttribute('aria-label', item.title + ' ' + item.actionLabel);
  btn.addEventListener('click', ev => onAction(item, ev.currentTarget));
  li.append(main, btn);
  list.append(li);
 }
 return list;
}

function jumpToOverviewDecisions(triggerEl) {
 const md = $('messengerDialog');
 if (md && md.open && typeof md.close === 'function') {
  try { md.close(); } catch {}
 }
 if (typeof closeCeoInboxDrawer === 'function') {
  const drawer = $('ceoInboxDrawer');
  if (drawer && !drawer.hidden) closeCeoInboxDrawer(false);
 }
 if (typeof closeSharedStatesDrawer === 'function') {
  const ss = $('sharedStatesDrawer');
  if (ss && !ss.hidden) closeSharedStatesDrawer(false);
 }
 setHomeSurface('overview', { leaveSubModes: true });
 renderHomeOverview(true);
 requestAnimationFrame(() => {
  const card = $('ovCardDecisions');
  if (!card) return;
  if (typeof card.scrollIntoView === 'function') {
   try { card.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch {}
  }
  card.classList.add('is-attention-focus');
  setTimeout(() => { card.classList.remove('is-attention-focus'); }, 1100);
  const firstAction = card.querySelector('.ov-item-act, .ov-empty-cta, .ov-card-link');
  const title = $('ovCardDecisionsTitle');
  const target = firstAction || title;
  if (target) {
   if (target === title && target.getAttribute('tabindex') == null) target.setAttribute('tabindex', '-1');
   if (typeof target.focus === 'function') {
    try { target.focus({ preventScroll: true }); } catch { try { target.focus(); } catch {} }
   }
  }
 });
}

function handleOverviewItemAction(item, triggerEl) {
 if (!item) return;
 if (item.kind === 'approval' || item.kind === 'review_task' || item.kind === 'schedule') {
  if (typeof openReviewDecisionModal === 'function') {
   openReviewDecisionModal(item, triggerEl || document.activeElement);
   return;
  }
 }
 if (item.kind === 'task') {
  if (Number.isInteger(item.taskId) && item.taskId > 0) {
   if (typeof focusBoardTask === 'function') focusBoardTask(item.taskId, true);
   else if (typeof setBoardMode === 'function') setBoardMode(true);
   if (typeof openTaskInspector === 'function') requestAnimationFrame(() => openTaskInspector(item.taskId, triggerEl || null));
  } else if (typeof setBoardMode === 'function') {
   setBoardMode(true);
  }
 } else if (item.kind === 'schedule') {
  if (typeof setScheduleMode === 'function') setScheduleMode(true);
 } else if (item.kind === 'queued_bot') {
  if (item.peerId && typeof openMessengerRoom === 'function') openMessengerRoom('direct:' + item.peerId);
 } else if (item.kind === 'bot') {
  if (item.peerId) {
   if (typeof selectPeer === 'function') selectPeer(item.peerId, { switchTab: true });
   if (typeof setInspectorCollapsed === 'function') setInspectorCollapsed(false);
  }
 }
}

function renderHomeOverview(force) {
 if (typeof renderExecDashboardV4 === 'function') {
  renderExecDashboardV4(force);
  return;
 }
 const host = $('homeOverviewSpace');
 if (!host) return;
 const snap = typeof displayed !== 'undefined' ? displayed : null;
 const model = computeOverviewModel(snap);
 const updatedIso = snap && snap.ts ? String(snap.ts) : '';
 const sig = [
  ovIsEn() ? 'en' : 'ko',
  updatedIso,
  model.decisions.total,
  model.decisions.items.map(i => i.key + ':' + i.title).join(','),
  model.issues.total,
  model.issues.items.map(i => i.key + ':' + i.badge).join(','),
  model.progress.todayDone,
  model.progress.completionRate,
  model.progress.total,
  model.progress.inProgress,
  model.progress.queued,
  model.progress.review,
  model.progress.done,
  model.progress.companyUnits.map(u => u.id + ':' + u.measureSummary).join(','),
  model.bots.online,
  model.bots.working,
  model.bots.offline,
  model.bots.queued,
  model.bots.preview.map(b => b.id + ':' + (b.working ? 'w' : b.online ? 'o' : 'x') + ':' + b.queued).join(','),
 ].join('|');

 if (!force && sig === overviewLastRenderSig) return;
 overviewLastRenderSig = sig;

 const activeEl = document.activeElement;
 const focusedOvKey = activeEl && host.contains(activeEl) && activeEl.dataset ? activeEl.dataset.ovKey || '' : '';

 const wrap = ovEl('div', 'ov-wrap');

 // Minimal header bar inside Overview
 const head = ovEl('header', 'ov-head');
 const headLeft = ovEl('div', 'ov-head-left');
 headLeft.append(
  ovEl('h1', 'ov-title', ovT('홈 · 개요', 'Overview')),
  ovEl('span', 'ov-sync', snap && typeof relative === 'function' ? ovT('갱신 ', 'Updated ') + relative(snap.ts) : ovT('실시간 연결 대기 중', 'Waiting for live snapshot')),
 );
 const headRight = ovEl('div', 'ov-head-right');
 const boardJumpBtn = ovEl('button', 'ov-head-btn', ovT('현황판 보기', 'Task Board'));
 boardJumpBtn.type = 'button';
 boardJumpBtn.dataset.ovKey = 'head-board';
 boardJumpBtn.setAttribute('aria-label', ovT('업무 현황판으로 이동', 'Open task board'));
 boardJumpBtn.addEventListener('click', () => { if (typeof setBoardMode === 'function') setBoardMode(true); });
 const topoJumpBtn = ovEl('button', 'ov-head-btn', ovT('토폴로지 보기', 'View Topology'));
 topoJumpBtn.type = 'button';
 topoJumpBtn.dataset.ovKey = 'head-topo';
 topoJumpBtn.setAttribute('aria-label', ovT('실시간 토폴로지 화면으로 전환', 'Switch to live topology'));
 topoJumpBtn.addEventListener('click', () => setHomeSurface('topology'));
 headRight.append(boardJumpBtn, topoJumpBtn);
 head.append(headLeft, headRight);
 wrap.append(head);

 const grid = ovEl('div', 'ov-grid');

 // Card 1: 지금 결정 필요
 const cardDec = ovEl('section', 'ov-card');
 cardDec.id = 'ovCardDecisions';
 cardDec.setAttribute('aria-labelledby', 'ovCardDecisionsTitle');
 const decHead = ovEl('div', 'ov-card-head');
 const decTitleWrap = ovEl('div', 'ov-card-title-row');
 const decTitle = ovEl('h2', 'ov-card-title', ovT('지금 결정 필요', 'Needs Decision'));
 decTitle.id = 'ovCardDecisionsTitle';
 decTitleWrap.append(decTitle, ovEl('span', 'ov-count' + (model.decisions.total > 0 ? ' is-warn' : ''), String(model.decisions.total)));
 const decHeadBtn = ovEl('button', 'ov-card-link', ovT('확인 필요 모아보기', 'Filter Needs Review'));
 decHeadBtn.type = 'button';
 decHeadBtn.dataset.ovKey = 'dec-board-review';
 decHeadBtn.addEventListener('click', () => {
  if (typeof applyBoardFilterPreset === 'function') applyBoardFilterPreset({ status: 'review' });
  if (typeof setBoardMode === 'function') setBoardMode(true);
 });
 decHead.append(decTitleWrap, decHeadBtn);
 cardDec.append(
  decHead,
  ovBuildItemList(
   model.decisions.items,
   handleOverviewItemAction,
   ovT('지금 결정하거나 확인이 필요한 항목이 없습니다.', 'Nothing waiting for your decision right now.'),
   ovT('업무 현황판 보기', 'Open Task Board'),
   () => { if (typeof setBoardMode === 'function') setBoardMode(true); },
  ),
 );

 // Card 2: 문제 · 병목
 const cardIss = ovEl('section', 'ov-card');
 cardIss.setAttribute('aria-labelledby', 'ovCardIssuesTitle');
 const issHead = ovEl('div', 'ov-card-head');
 const issTitleWrap = ovEl('div', 'ov-card-title-row');
 const issTitle = ovEl('h2', 'ov-card-title', ovT('문제 · 병목', 'Issues & Bottlenecks'));
 issTitle.id = 'ovCardIssuesTitle';
 issTitleWrap.append(issTitle, ovEl('span', 'ov-count' + (model.issues.total > 0 ? ' is-danger' : ''), String(model.issues.total)));
 const issHeadBtn = ovEl('button', 'ov-card-link', ovT('토폴로지 점검', 'Check Topology'));
 issHeadBtn.type = 'button';
 issHeadBtn.dataset.ovKey = 'iss-topo';
 issHeadBtn.addEventListener('click', () => setHomeSurface('topology'));
 issHead.append(issTitleWrap, issHeadBtn);
 cardIss.append(
  issHead,
  ovBuildItemList(
   model.issues.items,
   handleOverviewItemAction,
   ovT('감지된 오프라인 봇이나 업무 병목이 없습니다.', 'No offline bots or bottlenecks detected.'),
   ovT('토폴로지 확인', 'Inspect Topology'),
   () => setHomeSurface('topology'),
  ),
 );

 // Card 3: 오늘 진행 · 성과
 const cardProg = ovEl('section', 'ov-card');
 cardProg.setAttribute('aria-labelledby', 'ovCardProgressTitle');
 const progHead = ovEl('div', 'ov-card-head');
 const progTitleWrap = ovEl('div', 'ov-card-title-row');
 const progTitle = ovEl('h2', 'ov-card-title', ovT('오늘 진행 · 성과', 'Today Progress & Results'));
 progTitle.id = 'ovCardProgressTitle';
 progTitleWrap.append(progTitle, ovEl('span', 'ov-count is-teal', model.progress.completionRate + '%'));
 const progHeadBtn = ovEl('button', 'ov-card-link', ovT('현황판 보기', 'Open Board'));
 progHeadBtn.type = 'button';
 progHeadBtn.dataset.ovKey = 'prog-board';
 progHeadBtn.addEventListener('click', () => { if (typeof setBoardMode === 'function') setBoardMode(true); });
 progHead.append(progTitleWrap, progHeadBtn);

 const kpiRow = ovEl('div', 'ov-kpi-row');
 const makeKpi = (lbl, val, cls) => {
  const box = ovEl('div', 'ov-kpi' + (cls ? ' ' + cls : ''));
  box.append(ovEl('span', 'ov-kpi-lbl', lbl), ovEl('strong', 'ov-kpi-val', String(val)));
  return box;
 };
 kpiRow.append(
  makeKpi(ovT('오늘 완료', 'Done Today'), model.progress.todayDone, 'is-teal'),
  makeKpi(ovT('전체 완료율', 'Completion'), model.progress.completionRate + '%', ''),
  makeKpi(ovT('진행 중', 'Active'), model.progress.inProgress, ''),
  makeKpi(ovT('대기 · 확인 필요', 'Queued & Review'), model.progress.queued + model.progress.review, ''),
 );

 const bar = ovEl('div', 'ov-progress-bar');
 bar.setAttribute('role', 'img');
 bar.setAttribute('aria-label', ovT(
  '업무 진행 현황: 완료 ' + model.progress.done + '건, 진행 중 ' + model.progress.inProgress + '건, 확인 필요 ' + model.progress.review + '건, 대기 ' + model.progress.queued + '건',
  'Task progress: ' + model.progress.done + ' done, ' + model.progress.inProgress + ' active, ' + model.progress.review + ' needs review, ' + model.progress.queued + ' queued',
 ));
 if (model.progress.total > 0) {
  const segs = [
   ['done', model.progress.done],
   ['in_progress', model.progress.inProgress],
   ['review', model.progress.review],
   ['queued', model.progress.queued],
  ];
  for (const [st, cnt] of segs) {
   if (cnt <= 0) continue;
   const seg = ovEl('span', 'ov-progress-seg s-' + st);
   seg.style.flexGrow = String(cnt);
   seg.style.flexBasis = '0';
   bar.append(seg);
  }
 }
 cardProg.append(progHead, kpiRow, bar);

 if (model.progress.companyUnits.length) {
  const compBox = ovEl('div', 'ov-company-box');
  const compHead = ovEl('div', 'ov-company-head');
  compHead.append(ovEl('span', 'ov-company-lbl', ovT('회사 목표 · 결과 지표', 'Company Goals & Measures')));
  if (typeof openHubBotCompany === 'function') {
   const compBtn = ovEl('button', 'ov-card-link', ovT('회사 보기', 'Open Company'));
   compBtn.type = 'button';
   compBtn.dataset.ovKey = 'prog-company';
   compBtn.addEventListener('click', () => openHubBotCompany());
   compHead.append(compBtn);
  }
  const compList = ovEl('ul', 'ov-company-list');
  for (const unit of model.progress.companyUnits) {
   const li = ovEl('li', 'ov-company-row');
   li.append(
    ovEl('strong', 'ov-company-name', unit.name),
    ovEl('span', 'ov-company-measure', unit.measureSummary || unit.goal || ovT('지표 미등록', 'No measure yet')),
   );
   compList.append(li);
  }
  compBox.append(compHead, compList);
  cardProg.append(compBox);
 } else {
  const footNote = ovEl('p', 'ov-prog-foot', model.progress.total
   ? ovT('전체 ' + model.progress.total + '건 중 ' + model.progress.done + '건 완료', model.progress.done + ' of ' + model.progress.total + ' tasks completed')
   : ovT('등록된 업무가 아직 없습니다. 현황판에서 첫 업무를 추가하세요.', 'No tasks yet. Add your first task on the board.'));
  cardProg.append(footNote);
 }

 // Card 4: 봇 · 대기 현황
 const cardBots = ovEl('section', 'ov-card');
 cardBots.setAttribute('aria-labelledby', 'ovCardBotsTitle');
 const botsHead = ovEl('div', 'ov-card-head');
 const botsTitleWrap = ovEl('div', 'ov-card-title-row');
 const botsTitle = ovEl('h2', 'ov-card-title', ovT('봇 · 대기 현황', 'Bots & Queue'));
 botsTitle.id = 'ovCardBotsTitle';
 botsTitleWrap.append(botsTitle, ovEl('span', 'ov-count', String(model.bots.online + model.bots.offline)));
 const botsHeadBtn = ovEl('button', 'ov-card-link', ovT('봇 관리', 'Bot Manager'));
 botsHeadBtn.type = 'button';
 botsHeadBtn.dataset.ovKey = 'bots-manage';
 botsHeadBtn.addEventListener('click', () => { if (typeof setInspectorCollapsed === 'function') setInspectorCollapsed(false); });
 botsHead.append(botsTitleWrap, botsHeadBtn);

 const statGrid = ovEl('div', 'ov-stat-grid');
 const makeStatBtn = (id, lbl, val, dotCls, onClick, isPopover) => {
  const btn = ovEl('button', 'ov-stat-btn' + (isPopover && val > 0 ? ' is-warn' : ''));
  btn.type = 'button';
  btn.id = id;
  btn.dataset.ovKey = id;
  if (isPopover) {
   btn.setAttribute('aria-haspopup', 'dialog');
   btn.setAttribute('aria-controls', 'queueBreakdownPopover');
   const pop = $('queueBreakdownPopover');
   btn.setAttribute('aria-expanded', String(Boolean(pop && !pop.hidden)));
  }
  btn.setAttribute('aria-label', lbl + ' ' + val);
  const top = ovEl('span', 'ov-stat-top');
  const dot = ovEl('i', 'dot ' + dotCls);
  dot.setAttribute('aria-hidden', 'true');
  top.append(dot, ovEl('span', 'ov-stat-lbl', lbl));
  btn.append(top, ovEl('strong', 'ov-stat-val', String(val)));
  btn.addEventListener('click', ev => onClick(ev.currentTarget));
  return btn;
 };
 statGrid.append(
  makeStatBtn('ovStatOnline', ovT('온라인', 'Online'), model.bots.online, model.bots.online > 0 ? '' : 'off', () => jumpTopologyWithFilter('online'), false),
  makeStatBtn('ovStatWorking', ovT('작업 중', 'Working'), model.bots.working, model.bots.working > 0 ? 'working' : 'off', () => jumpTopologyWithFilter('working'), false),
  makeStatBtn('ovStatOffline', ovT('오프라인', 'Offline'), model.bots.offline, 'off', () => jumpTopologyWithFilter('offline'), false),
  makeStatBtn('ovStatQueued', ovT('대기', 'Queued'), model.bots.queued, model.bots.queued > 0 ? 'warn' : 'off', trigger => toggleQueuePopover(trigger), true),
 );

 cardBots.append(botsHead, statGrid);

 if (model.bots.preview.length) {
  const botList = ovEl('ul', 'ov-bot-list');
  for (const b of model.bots.preview) {
   const li = ovEl('li', 'ov-bot-row');
   const btn = ovEl('button', 'ov-bot-btn');
   btn.type = 'button';
   btn.dataset.ovKey = 'bot:' + b.id;
   const stCls = b.working ? 'working' : b.online ? '' : 'off';
   const dot = ovEl('i', 'dot ' + stCls);
   dot.setAttribute('aria-hidden', 'true');
   const statusLabel = b.working ? ovT('작업 중', 'Working') : b.online ? ovT('온라인', 'Online') : ovT('오프라인', 'Offline');
   btn.setAttribute('aria-label', b.label + ' ' + statusLabel + (b.queued > 0 ? ' ' + ovT('대기 ' + b.queued + '건', b.queued + ' queued') : '') + ' ' + ovT('대화 열기', 'Open chat'));
   btn.append(dot, ovEl('span', 'ov-bot-name', b.label));
   if (b.queued > 0) btn.append(ovEl('span', 'ov-pill is-warn', ovT('대기 ' + b.queued, 'Q ' + b.queued)));
   btn.append(ovEl('span', 'ov-bot-state', statusLabel));
   btn.addEventListener('click', () => { if (typeof openMessengerRoom === 'function') openMessengerRoom('direct:' + b.id); });
   li.append(btn);
   botList.append(li);
  }
  cardBots.append(botList);
 } else {
  const empty = ovEl('div', 'ov-empty');
  empty.append(ovEl('p', 'ov-empty-msg', ovT('연결된 봇이 아직 없습니다.', 'No bots connected yet.')));
  const addBtn = ovEl('button', 'ov-empty-cta', ovT('+ 새 봇 연결', '+ Connect Bot'));
  addBtn.type = 'button';
  addBtn.addEventListener('click', () => { if (typeof openRegisterModal === 'function') openRegisterModal('peer'); });
  empty.append(addBtn);
  cardBots.append(empty);
 }

 grid.append(cardDec, cardIss, cardProg, cardBots);
 wrap.append(grid);
 host.replaceChildren(wrap);

 if (focusedOvKey) {
  const target = host.querySelector('[data-ov-key="' + focusedOvKey.replace(/"/g, '') + '"]');
  if (target && typeof target.focus === 'function') target.focus();
 }
}

function renderHomeOverviewIfVisible() {
 if (typeof maybeRefreshExecDecisionWorkspaceOnSnapshot === 'function' && typeof displayed !== 'undefined') {
  maybeRefreshExecDecisionWorkspaceOnSnapshot(displayed);
 }
 if (document.body && document.body.classList.contains('overview-mode')) {
  renderHomeOverview(false);
 }
}

// --- #2: Unified Topology status filter & authoritative counts ---
function syncStatusFilterPills() {
 const cur = typeof filter !== 'undefined' ? String(filter || 'all') : 'all';
 const viewFilters = $('viewFilters');
 if (viewFilters) {
  for (const btn of viewFilters.querySelectorAll('button[data-filter]')) {
   btn.setAttribute('aria-pressed', String(btn.dataset.filter === cur));
  }
 }
 const pairs = [
  ['onlineLight', 'online'],
  ['workingLight', 'working'],
  ['offlineLight', 'offline'],
  ['topoAllPill', 'all'],
  ['topoOnlinePill', 'online'],
  ['topoWorkingPill', 'working'],
  ['topoOfflinePill', 'offline'],
  ['topoManagedPill', 'managed'],
 ];
 for (const [id, statusKey] of pairs) {
  const node = $(id);
  if (node) node.setAttribute('aria-pressed', String(cur === statusKey));
 }
}

function togglePeerStatusFilter(statusKey) {
 if (typeof filter === 'undefined') return;
 filter = (statusKey === 'all' || filter === statusKey) ? 'all' : statusKey;
 syncStatusFilterPills();
 if (typeof renderPeers === 'function') renderPeers();
 if (typeof renderTopology === 'function') renderTopology();
}

function jumpTopologyWithFilter(statusKey) {
 if (typeof filter !== 'undefined') filter = statusKey;
 syncStatusFilterPills();
 setHomeSurface('topology');
 if (typeof renderPeers === 'function') renderPeers();
}

function syncTopologyStatusCounts(onCount, workCount, offCount, queuedCount, allCount, managedCount) {
 const setTxt = (id, val) => { const n = $(id); if (n && n.textContent !== String(val)) n.textContent = String(val); };
 const authAll = allCount != null ? allCount : (typeof botPeers === 'function' ? botPeers().length : null);
 const authManaged = managedCount != null ? managedCount : (typeof botPeers === 'function' && typeof managed === 'function' ? botPeers().filter(managed).length : null);
 if (authAll != null) setTxt('topoAllCount', authAll);
 setTxt('topoOnlineCount', onCount);
 setTxt('topoWorkingCount', workCount);
 setTxt('topoOfflineCount', offCount);
 if (authManaged != null) setTxt('topoManagedCount', authManaged);
 const setDot = (id, cls) => { const n = $(id); if (n && n.className !== cls) n.className = cls; };
 setDot('topoOnlineDot', onCount > 0 ? 'dot' : 'dot off');
 setDot('topoWorkingDot', workCount > 0 ? 'dot working' : 'dot off');
 setDot('topoOfflineDot', 'dot off');
 syncStatusFilterPills();
}

// --- #3: Explainable & actionable `대기` count popover ---
function positionAnchoredPopover(popover, anchor) {
 if (!popover) return;
 const vw = window.innerWidth || 1024;
 const vh = window.innerHeight || 768;
 const popW = Math.min(360, vw - 24);
 const popH = popover.offsetHeight || 260;
 let left = Math.round((vw - popW) / 2);
 let top = 64;
 if (anchor && typeof anchor.getBoundingClientRect === 'function') {
  const rect = anchor.getBoundingClientRect();
  left = Math.round(rect.left + rect.width / 2 - popW / 2);
  top = Math.round(rect.bottom + 8);
  if (top + popH > vh - 12 && rect.top - popH - 8 > 12) {
   top = Math.round(rect.top - popH - 8);
  }
 }
 left = Math.max(12, Math.min(vw - popW - 12, left));
 top = Math.max(12, Math.min(vh - Math.min(popH, vh - 24) - 12, top));
 popover.style.left = left + 'px';
 popover.style.top = top + 'px';
}

function syncQueueTriggerExpanded(expanded) {
 for (const id of ['queueLight', 'ovStatQueued']) {
  const btn = $(id);
  if (btn) btn.setAttribute('aria-expanded', String(Boolean(expanded)));
 }
}

function renderQueuePopover(force) {
 const pop = $('queueBreakdownPopover');
 const list = $('queuePopoverList');
 const totalEl = $('queuePopoverTotal');
 const subEl = $('queuePopoverSub');
 const titleEl = $('queuePopoverTitle');
 if (!pop || !list) return;
 const snap = typeof displayed !== 'undefined' ? displayed : null;
 const model = computeOverviewModel(snap);
 const q = model.bots;
 const execData = (typeof execV4State !== 'undefined' && execV4State && execV4State.data && !execV4State.data._fallback) ? execV4State.data : null;
 const sq = (execData && execData.kpis && execData.kpis.queues) || null;
 const hasSeparated = Boolean(sq && typeof openExecHumanUnreadDrawer === 'function' && typeof openExecBotDeliveryDrawer === 'function');
 const sig = [
  ovIsEn() ? 'en' : 'ko',
  hasSeparated ? 'sep' : 'fb',
  q.queued,
  q.brokerExtraQueued,
  sq ? [sq.human_unread_total, sq.human_action_total, sq.human_silent_routine_total, sq.bot_delivery_total, sq.bot_online_stuck_total, sq.orphan_total].join(':') : '',
  q.queuedBreakdown.map(r => r.peer.id + ':' + r.count + ':' + (r.online ? '1' : '0')).join(','),
 ].join('|');
 if (!force && sig === queuePopoverLastSig) return;
 queuePopoverLastSig = sig;

 const combinedTotal = hasSeparated
  ? (ovNum(sq.human_unread_total) + ovNum(sq.bot_delivery_total) + ovNum(sq.orphan_total))
  : q.queued;
 const displayTotal = q.queued > 0 ? q.queued : combinedTotal;

 if (titleEl) titleEl.textContent = ovT('미전달 메시지 상세', 'Undelivered Messages');
 if (totalEl) totalEl.textContent = ovT(displayTotal + '건', String(displayTotal));
 if (subEl) subEl.textContent = ovT(
  '사람 미확인·봇 미전달 합산 기준이며 아래에서 사람 확인 큐·봇 전달 큐·레거시 고아로 분리해 확인합니다.',
  'Combined server total of unconfirmed human messages and undelivered bot messages, split by SSOT queue below.',
 );

 list.replaceChildren();
 if (hasSeparated) {
  const humanTotal = ovNum(sq.human_unread_total);
  const humanAction = ovNum(sq.human_action_total);
  const humanSilent = ovNum(sq.human_silent_routine_total);
  const humanInfo = Math.max(0, humanTotal - humanAction - humanSilent);
  const botTotal = ovNum(sq.bot_delivery_total);
  const botActionable = ovNum(sq.bot_actionable_pending_total != null ? sq.bot_actionable_pending_total : sq.bot_online_stuck_total);
  const botOffline = ovNum(sq.bot_offline_waiting_total != null ? sq.bot_offline_waiting_total : Math.max(0, botTotal - botActionable));
  const botUnk = ovNum(sq.bot_delivery_ack_unknown_total);
  const botRes = ovNum(sq.bot_resolved_or_informational_total);
  const orphanTotal = ovNum(sq.orphan_total);

  const grid = ovEl('div', 'qp-split-grid');

  // 1) Human confirmation / unread queue card
  const hCard = ovEl('div', 'qp-split-card' + (humanAction > 0 ? ' is-warn' : ''));
  const hHead = ovEl('div', 'qp-split-head');
  hHead.append(
   ovEl('span', 'qp-split-title', ovT('사람 확인 대기 큐', 'Human Unread Queue')),
   ovEl('span', 'qp-cnt', ovT(humanTotal + '건', String(humanTotal))),
  );
  hCard.append(
   hHead,
   ovEl('div', 'qp-split-meta', ovT(
    '확인 필요 ' + humanAction + ' · 일반 안내 ' + humanInfo + ' · 무음 루틴 ' + humanSilent,
    'Action ' + humanAction + ' · Info ' + humanInfo + ' · Silent ' + humanSilent,
   )),
  );
  const hActs = ovEl('div', 'qp-split-acts');
  const hAllBtn = ovEl('button', 'qp-act-btn', ovT('사람 미확인 큐 열기', 'Open Human Queue'));
  hAllBtn.type = 'button';
  hAllBtn.dataset.qpAction = 'human-queue';
  hAllBtn.addEventListener('click', ev => {
   closeQueuePopover(false);
   openExecHumanUnreadDrawer({ kind: 'all' }, ev.currentTarget);
  });
  hActs.append(hAllBtn);
  if (humanAction > 0) {
   const hActBtn = ovEl('button', 'qp-act-btn', ovT('확인 필요 (' + humanAction + ')', 'Action (' + humanAction + ')'));
   hActBtn.type = 'button';
   hActBtn.dataset.qpAction = 'human-action';
   hActBtn.addEventListener('click', ev => {
    closeQueuePopover(false);
    openExecHumanUnreadDrawer({ kind: 'action' }, ev.currentTarget);
   });
   hActs.append(hActBtn);
  }
  if (humanSilent > 0) {
   const hSilBtn = ovEl('button', 'qp-act-btn', ovT('무음 루틴 (' + humanSilent + ')', 'Silent (' + humanSilent + ')'));
   hSilBtn.type = 'button';
   hSilBtn.dataset.qpAction = 'human-silent';
   hSilBtn.addEventListener('click', ev => {
    closeQueuePopover(false);
    openExecHumanUnreadDrawer({ kind: 'silent' }, ev.currentTarget);
   });
   hActs.append(hSilBtn);
  }
  hCard.append(hActs);
  grid.append(hCard);

  // 2) Bot delivery queue card (with per-bot rows opening actual undelivered message drawer, NEVER bot inspector!)
  const bCard = ovEl('div', 'qp-split-card' + (botActionable > 0 ? ' is-danger' : (botTotal > 0 ? ' is-warn' : '')));
  const bHead = ovEl('div', 'qp-split-head');
  bHead.append(
   ovEl('span', 'qp-split-title', ovT('봇 전달 대기 큐', 'Bot Delivery Queue')),
   ovEl('span', 'qp-cnt', ovT(botTotal + '건', String(botTotal))),
  );
  const botMetaParts = [
   ovT('조치 필요 ' + botActionable, 'Actionable ' + botActionable),
   ovT('오프라인 ' + botOffline, 'Offline ' + botOffline),
  ];
  if (botUnk > 0) botMetaParts.push(ovT('확인 불명 ' + botUnk, 'ACK Unk ' + botUnk));
  if (botRes > 0) botMetaParts.push(ovT('종결·참고 ' + botRes, 'Resolved/Info ' + botRes));
  bCard.append(
   bHead,
   ovEl('div', 'qp-split-meta', botMetaParts.join(' · ')),
  );
  const botQueuedRows = q.queuedBreakdown.filter(entry => entry && entry.peer && String(entry.peer.role || '').toLowerCase() !== 'human');
  if (botQueuedRows.length) {
   const ul = ovEl('ul', 'qp-list');
   for (const entry of botQueuedRows.slice(0, 6)) {
    const li = ovEl('li', 'qp-row');
    const meta = ovEl('div', 'qp-meta');
    const dot = ovEl('i', 'dot ' + (entry.online ? '' : 'off'));
    dot.setAttribute('aria-hidden', 'true');
    const stText = entry.online ? ovT('온라인', 'Online') : ovT('오프라인', 'Offline');
    meta.append(dot, ovEl('span', 'qp-name', entry.label), ovEl('span', 'qp-state', stText));
    const right = ovEl('div', 'qp-right');
    right.append(ovEl('span', 'qp-cnt', ovT(entry.count + '건', String(entry.count))));
    const detailBtn = ovEl('button', 'qp-act-btn', ovT('상세', 'Messages'));
    detailBtn.type = 'button';
    detailBtn.dataset.qpBotDetail = entry.peer.id;
    detailBtn.setAttribute('aria-label', entry.label + ' ' + ovT('미전달 메시지 상세 열기', 'open undelivered messages'));
    detailBtn.addEventListener('click', ev => {
     closeQueuePopover(false);
     openExecBotDeliveryDrawer({ botId: entry.peer.id }, ev.currentTarget);
    });
    right.append(detailBtn);
    li.append(meta, right);
    ul.append(li);
   }
   bCard.append(ul);
  }
  const bActs = ovEl('div', 'qp-split-acts');
  const bAllBtn = ovEl('button', 'qp-act-btn', ovT('봇 전달 큐 전체 열기', 'Open Bot Queue'));
  bAllBtn.type = 'button';
  bAllBtn.dataset.qpAction = 'bot-queue';
  bAllBtn.addEventListener('click', ev => {
   closeQueuePopover(false);
   openExecBotDeliveryDrawer({}, ev.currentTarget);
  });
  bActs.append(bAllBtn);
  bCard.append(bActs);
  grid.append(bCard);

  // 3) Legacy / orphan queue card (strictly separated)
  if (orphanTotal > 0) {
   const oCard = ovEl('div', 'qp-split-card');
   const oHead = ovEl('div', 'qp-split-head');
   oHead.append(
    ovEl('span', 'qp-split-title', ovT('레거시 · 미등록 대상', 'Legacy / Orphans')),
    ovEl('span', 'qp-cnt', ovT(orphanTotal + '건', String(orphanTotal))),
   );
   oCard.append(
    oHead,
    ovEl('div', 'qp-split-meta', ovT('dashboard/삭제된 봇 등 비등록 대상 별도 분리', 'Unregistered/virtual targets separated from active queues')),
   );
   const oActs = ovEl('div', 'qp-split-acts');
   const oBtn = ovEl('button', 'qp-act-btn', ovT('고아 목록 보기', 'Inspect Orphans'));
   oBtn.type = 'button';
   oBtn.dataset.qpAction = 'orphan-queue';
   oBtn.addEventListener('click', ev => {
    closeQueuePopover(false);
    openExecBotDeliveryDrawer({ focusOrphans: true }, ev.currentTarget);
   });
   oActs.append(oBtn);
   oCard.append(oActs);
   grid.append(oCard);
  }

  list.append(grid);
  return;
 }

 if (q.queued === 0) {
  const empty = ovEl('div', 'qp-empty');
  empty.append(ovEl('p', 'qp-empty-msg', ovT('대기 중인 미전달 메시지가 없습니다. 모든 메시지가 정상 전달되었습니다.', 'No queued messages right now. All messages have been delivered.')));
  const chatBtn = ovEl('button', 'qp-act-btn', ovT('대화방 열기', 'Open Chat'));
  chatBtn.type = 'button';
  chatBtn.addEventListener('click', () => {
   closeQueuePopover(false);
   if (typeof openMessengerRoom === 'function') openMessengerRoom('all');
  });
  empty.append(chatBtn);
  list.append(empty);
  return;
 }

 const ul = ovEl('ul', 'qp-list');
 for (const entry of q.queuedBreakdown) {
  const li = ovEl('li', 'qp-row');
  const meta = ovEl('div', 'qp-meta');
  const dot = ovEl('i', 'dot ' + (entry.online ? '' : 'off'));
  dot.setAttribute('aria-hidden', 'true');
  const stText = entry.online ? ovT('온라인', 'Online') : ovT('오프라인', 'Offline');
  meta.append(dot, ovEl('span', 'qp-name', entry.label), ovEl('span', 'qp-state', stText));
  const right = ovEl('div', 'qp-right');
  right.append(ovEl('span', 'qp-cnt', ovT(entry.count + '건', String(entry.count))));
  const detailBtn = ovEl('button', 'qp-act-btn', ovT('상세', 'Messages'));
  detailBtn.type = 'button';
  detailBtn.dataset.qpBotDetail = entry.peer.id;
  detailBtn.setAttribute('aria-label', entry.label + ' ' + ovT('미전달 메시지 상세 열기', 'open undelivered messages'));
  detailBtn.addEventListener('click', ev => {
   closeQueuePopover(false);
   if (typeof openExecBotDeliveryDrawer === 'function') {
    openExecBotDeliveryDrawer({ botId: entry.peer.id }, ev.currentTarget);
   } else {
    if (typeof selectPeer === 'function') selectPeer(entry.peer.id, { switchTab: true });
    if (typeof setInspectorCollapsed === 'function') setInspectorCollapsed(false);
   }
  });
  right.append(detailBtn);
  li.append(meta, right);
  ul.append(li);
 }
 if (q.brokerExtraQueued > 0) {
  const li = ovEl('li', 'qp-row is-extra');
  const meta = ovEl('div', 'qp-meta');
  meta.append(ovEl('span', 'qp-name', ovT('사람 미확인 · 기타 미전달', 'Human unconfirmed · other undelivered')));
  const right = ovEl('div', 'qp-right');
  right.append(ovEl('span', 'qp-cnt', ovT(q.brokerExtraQueued + '건', String(q.brokerExtraQueued))));
  if (typeof openExecHumanUnreadDrawer === 'function') {
   const hBtn = ovEl('button', 'qp-act-btn', ovT('상세', 'Inspect'));
   hBtn.type = 'button';
   hBtn.addEventListener('click', ev => {
    closeQueuePopover(false);
    openExecHumanUnreadDrawer({}, ev.currentTarget);
   });
   right.append(hBtn);
  }
  li.append(meta, right);
  ul.append(li);
 }
 list.append(ul);
}

function openQueuePopover(anchor) {
 const pop = $('queueBreakdownPopover');
 if (!pop) return;
 closeTopoHelpPopover(false);
 queuePopoverAnchor = anchor || document.activeElement;
 queuePopoverReturnFocus = document.activeElement;
 renderQueuePopover(true);
 pop.hidden = false;
 syncQueueTriggerExpanded(true);
 positionAnchoredPopover(pop, queuePopoverAnchor);
 const closeBtn = $('queuePopoverClose');
 if (closeBtn && typeof closeBtn.focus === 'function') closeBtn.focus();
}

function closeQueuePopover(restoreFocus) {
 const pop = $('queueBreakdownPopover');
 if (!pop || pop.hidden) return;
 pop.hidden = true;
 syncQueueTriggerExpanded(false);
 if (restoreFocus && queuePopoverReturnFocus && queuePopoverReturnFocus.isConnected && typeof queuePopoverReturnFocus.focus === 'function') {
  queuePopoverReturnFocus.focus();
 }
 queuePopoverReturnFocus = null;
}

function toggleQueuePopover(anchor) {
 const pop = $('queueBreakdownPopover');
 if (!pop) return;
 if (!pop.hidden && queuePopoverAnchor === anchor) closeQueuePopover(true);
 else openQueuePopover(anchor);
}

function refreshQueuePopoverIfOpen() {
 const pop = $('queueBreakdownPopover');
 if (pop && !pop.hidden) renderQueuePopover(false);
}

// --- #4: Topology Help Popover ---
function openTopoHelpPopover() {
 const pop = $('topoHelpPopover');
 const btn = $('topoHelpBtn');
 if (!pop || !btn) return;
 closeQueuePopover(false);
 topoHelpReturnFocus = document.activeElement;
 pop.hidden = false;
 btn.setAttribute('aria-expanded', 'true');
 const closeBtn = $('topoHelpClose');
 if (closeBtn && typeof closeBtn.focus === 'function') closeBtn.focus();
}

function closeTopoHelpPopover(restoreFocus) {
 const pop = $('topoHelpPopover');
 const btn = $('topoHelpBtn');
 if (!pop || pop.hidden) return;
 pop.hidden = true;
 if (btn) btn.setAttribute('aria-expanded', 'false');
 if (restoreFocus && topoHelpReturnFocus && topoHelpReturnFocus.isConnected && typeof topoHelpReturnFocus.focus === 'function') {
  topoHelpReturnFocus.focus();
 }
 topoHelpReturnFocus = null;
}

// --- #6: Collapse `연결 상태` bar when healthy ---
function isConnStateHealthy(connected, stateLabel) {
 if (!connected) return false;
 const lbl = String(stateLabel || '').toUpperCase();
 if (!lbl) return true;
 return lbl === 'LIVE STREAM' || lbl === 'LIVE' || lbl === 'CONNECTED';
}

function syncConnHealthUi(connected, sum, koState) {
 const strip = $('netDiagStrip');
 const btn = $('connHealthBtn');
 const tip = $('connHealthTip');
 const healthy = isConnStateHealthy(connected, sum && sum.stateLabel);
 const stateWord = ovT(koState || (healthy ? '연결됨' : '연결 끊김'), (sum && sum.stateLabel) || (healthy ? 'LIVE' : 'OFFLINE'));
 const rttPart = sum && sum.rttLabel ? ' · ' + sum.rttLabel : '';
 const syncPart = sum && sum.lastSyncLabel && sum.lastSyncLabel !== '\u2014' ? ' · ' + sum.lastSyncLabel : '';
 const summaryLine = stateWord + rttPart + syncPart;
 if (btn) {
  btn.classList.toggle('is-healthy', healthy);
  btn.classList.toggle('is-unhealthy', !healthy);
  btn.setAttribute('aria-label', ovT('허브 연결 상태: ', 'Hub connection: ') + summaryLine);
  btn.title = summaryLine;
 }
 if (tip) tip.textContent = summaryLine;
 if (strip) {
  const shouldShow = !healthy || connHealthForceOpen;
  strip.hidden = !shouldShow;
  strip.classList.toggle('is-unhealthy', !healthy);
 }
}

// --- #1, #15, #22: Board Compact Toolbar on-demand panels ---
function syncBoardQuickAddToggleUi() {
 const form = $('boardQuickAddForm');
 const btn = $('boardQuickAddToggleBtn');
 if (form) form.hidden = !boardQuickAddOpen;
 if (btn) {
  btn.setAttribute('aria-pressed', String(boardQuickAddOpen));
  btn.setAttribute('aria-expanded', String(boardQuickAddOpen));
 }
}

function setBoardQuickAddOpen(open, focusInput) {
 boardQuickAddOpen = Boolean(open);
 syncBoardQuickAddToggleUi();
 if (boardQuickAddOpen && focusInput) {
  const inp = $('boardQuickAddInput');
  if (inp && typeof inp.focus === 'function') inp.focus();
 }
}

function openBoardQuickAdd() {
 setBoardQuickAddOpen(true, true);
}

function syncBoardAnalyticsToolbarBtn(isOpen) {
 const btn = $('boardAnalyticsToolbarBtn');
 if (!btn) return;
 btn.setAttribute('aria-pressed', String(Boolean(isOpen)));
 btn.setAttribute('aria-expanded', String(Boolean(isOpen)));
}

function syncHomeOverviewLang() {
 const ovBtn = $('homeViewOverviewBtn');
 const topoBtn = $('homeViewTopologyBtn');
 const sw = $('homeSurfaceSwitch');
 if (sw) sw.setAttribute('aria-label', ovT('홈 화면 전환', 'Switch home view'));
 if (ovBtn) {
  ovBtn.textContent = ovT('홈', 'Home');
  ovBtn.setAttribute('aria-label', ovT('홈 개요 보기', 'View overview'));
 }
 if (topoBtn) {
  topoBtn.textContent = ovT('토폴로지', 'Topology');
  topoBtn.setAttribute('aria-label', ovT('실시간 토폴로지 보기', 'View live topology'));
 }
 const setLbl = (id, ko, en) => { const n = $(id); if (n) n.textContent = ovT(ko, en); };
 setLbl('topoAllLabel', '전체', 'All');
 setLbl('topoOnlineLabel', '온라인', 'Online');
 setLbl('topoWorkingLabel', '작업 중', 'Working');
 setLbl('topoOfflineLabel', '오프라인', 'Offline');
 setLbl('topoManagedLabel', '등록됨', 'Saved');
 setLbl('queueLightLabel', '미전달 메시지', 'Queued msgs');
 const qLight = $('queueLight');
 if (qLight) {
  const qTip = ovT('미전달 메시지 상세 보기 (사람 미확인·봇 전달 대기 합산)', 'View undelivered messages (includes human unconfirmed and bot queue)');
  qLight.setAttribute('aria-label', qTip);
  qLight.title = qTip;
 }
 const zOn = $('topoZoomOnlineBtn');
 if (zOn) {
  zOn.textContent = ovT('온라인 맞춤', 'Fit Online');
  const zLbl = ovT('온라인 봇 영역으로 카메라 줌 맞춤', 'Zoom camera to fit online bots');
  zOn.setAttribute('aria-label', zLbl);
  zOn.title = zLbl;
 }
 const vf = $('viewFilters');
 if (vf) vf.setAttribute('aria-label', ovT('봇 상태 필터', 'Bot status filter'));
 setLbl('topoHelpTitle', '토폴로지 안내', 'Topology Guide');
 setLbl('topoHelpBody', '봇을 클릭하면 대화방이 열리고, 호스트를 클릭하면 하위 봇 목록을 확인할 수 있습니다. 드래그로 이동하고 휠로 확대/축소하며 우클릭으로 빠른 작업을 실행합니다.', 'Click a bot to open chat, or click a host to view sub-bots. Drag to pan, scroll to zoom, and right-click a node for quick actions.');
 const helpBtn = $('topoHelpBtn');
 if (helpBtn) {
  const helpLbl = ovT('토폴로지 조작 안내', 'Topology help');
  helpBtn.setAttribute('aria-label', helpLbl);
  helpBtn.title = helpLbl;
 }
 const qaBtnLbl = $('boardQuickAddToggleLabel');
 if (qaBtnLbl) qaBtnLbl.textContent = ovT('빠른 추가', 'Quick Add');
 const qaBtn = $('boardQuickAddToggleBtn');
 if (qaBtn) qaBtn.setAttribute('aria-label', ovT('빠른 업무 추가 입력창 열기 또는 닫기', 'Toggle quick-add task bar'));
 const baBtnLbl = $('boardAnalyticsToolbarLabel');
 if (baBtnLbl) baBtnLbl.textContent = ovT('분석', 'Analytics');
 const baBtn = $('boardAnalyticsToolbarBtn');
 if (baBtn) baBtn.setAttribute('aria-label', ovT('업무 분석 요약 펼치기 또는 접기', 'Toggle board analytics summary'));

 renderHomeOverviewIfVisible();
 syncHomeLiveOpsStrip();
 refreshQueuePopoverIfOpen();
 if (typeof syncReviewDecisionModalLang === 'function') syncReviewDecisionModalLang();
}

function initHomeOverviewModule() {
 // Default to overview mode unless a board/schedule/room/object/detail hash or /board path is present.
 const rawHash = typeof location !== 'undefined' ? String(location.hash || '') : '';
 const rawPath = typeof location !== 'undefined' ? String(location.pathname || '') : '';
 const hasSubRoute = rawPath === '/board' || /^#(board|schedule|room|object|detail)\b/.test(rawHash);
 homeSurfaceMode = rawHash === '#topology' ? 'topology' : 'overview';
 if (!hasSubRoute) syncHomeSurfaceNav();

 if ($('homeViewOverviewBtn')) {
  $('homeViewOverviewBtn').addEventListener('click', () => setHomeSurface('overview'));
 }
 if ($('homeViewTopologyBtn')) {
  $('homeViewTopologyBtn').addEventListener('click', () => setHomeSurface('topology'));
 }

 // #2 Unified Topology status filter toggles (single click binding per button)
 const bindStatusToggle = (btn, statusKey) => {
  if (!btn || (btn.dataset && btn.dataset.topoFilterBound === '1')) return;
  if (btn.dataset) btn.dataset.topoFilterBound = '1';
  btn.addEventListener('click', () => togglePeerStatusFilter(statusKey));
 };
 const vfNav = $('viewFilters');
 if (vfNav) {
  for (const btn of vfNav.querySelectorAll('button[data-filter]')) {
   bindStatusToggle(btn, btn.dataset.filter || 'all');
  }
 }
 for (const [id, statusKey] of [
  ['onlineLight', 'online'],
  ['workingLight', 'working'],
  ['offlineLight', 'offline'],
  ['topoAllPill', 'all'],
  ['topoOnlinePill', 'online'],
  ['topoWorkingPill', 'working'],
  ['topoOfflinePill', 'offline'],
  ['topoManagedPill', 'managed'],
 ]) {
  bindStatusToggle($(id), statusKey);
 }

 // #3 Single Queue breakdown popover trigger
 if ($('queueLight')) $('queueLight').addEventListener('click', ev => toggleQueuePopover(ev.currentTarget));
 if ($('queuePopoverClose')) $('queuePopoverClose').addEventListener('click', () => closeQueuePopover(true));

 // #4 Topology help popover trigger
 if ($('topoHelpBtn')) {
  $('topoHelpBtn').addEventListener('click', () => {
   const pop = $('topoHelpPopover');
   if (pop && !pop.hidden) closeTopoHelpPopover(true);
   else openTopoHelpPopover();
  });
 }
 if ($('topoHelpClose')) $('topoHelpClose').addEventListener('click', () => closeTopoHelpPopover(true));

 // #6 Connection health dot click toggles manual diagnostic bar
 if ($('connHealthBtn')) {
  $('connHealthBtn').addEventListener('click', () => {
   connHealthForceOpen = !connHealthForceOpen;
   const strip = $('netDiagStrip');
   if (strip) strip.hidden = !connHealthForceOpen && !strip.classList.contains('is-unhealthy');
  });
 }

 // #1/#15/#22 Board on-demand toolbar toggles
 if ($('boardQuickAddToggleBtn')) {
  $('boardQuickAddToggleBtn').addEventListener('click', () => setBoardQuickAddOpen(!boardQuickAddOpen, !boardQuickAddOpen));
 }
 if ($('boardQuickAddInput')) {
  $('boardQuickAddInput').addEventListener('keydown', ev => {
   if (ev.key === 'Escape' && boardQuickAddOpen) {
    ev.preventDefault();
    setBoardQuickAddOpen(false, false);
    const btn = $('boardQuickAddToggleBtn');
    if (btn && typeof btn.focus === 'function') btn.focus();
   }
  });
 }
 if ($('boardAnalyticsToolbarBtn')) {
  $('boardAnalyticsToolbarBtn').addEventListener('click', () => {
   const legacy = $('boardAnalyticsToggle');
   if (legacy) legacy.click();
  });
 }
 syncBoardQuickAddToggleUi();

 // Global Escape & outside-click dismissal for popovers
 document.addEventListener('keydown', ev => {
  if (ev.key !== 'Escape') return;
  const qPop = $('queueBreakdownPopover');
  if (qPop && !qPop.hidden) { ev.preventDefault(); closeQueuePopover(true); return; }
  const hPop = $('topoHelpPopover');
  if (hPop && !hPop.hidden) { ev.preventDefault(); closeTopoHelpPopover(true); }
 });
 document.addEventListener('pointerdown', ev => {
  const tgt = ev.target;
  const qPop = $('queueBreakdownPopover');
  if (qPop && !qPop.hidden && !qPop.contains(tgt)) {
   const isTrigger = tgt && tgt.closest && tgt.closest('#queueLight,#ovStatQueued');
   if (!isTrigger) closeQueuePopover(false);
  }
  const hPop = $('topoHelpPopover');
  if (hPop && !hPop.hidden && !hPop.contains(tgt)) {
   const isTrigger = tgt && tgt.closest && tgt.closest('#topoHelpBtn');
   if (!isTrigger) closeTopoHelpPopover(false);
  }
 });

 syncHomeOverviewLang();
 renderHomeOverviewIfVisible();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initHomeOverviewModule);
else initHomeOverviewModule();
