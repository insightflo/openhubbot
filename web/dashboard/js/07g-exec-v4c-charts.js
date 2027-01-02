// --- Executive Dashboard v4c Phase 1 Semantic Charts & Phase 2 Honest Gates ---
// Dedicated renderer module keeping 07c-exec-dashboard-v4.js & 07e-exec-detail-workspace.js
// well under 1,500 lines. Uses safe DOM & SVG createElementNS only with full keyboard
// accessibility and single brand accent (--teal).
//
// Unified 4-Card Row 1 + Compact 1440x900 1-Screen Density:
//   Row 1: ① Line Chart (confirmed completed_at ONLY) | ② Single Donut | ③ Decisions+Bots | ④ Observed Utilization
//   Row 2: 01 Org (Absolute-Scaled Stacked Bars) | 02 Business (1-Row Horizontal Bullets) | 03 Ops (2-Box + 5-Bucket Age Histogram)
//   Row 3: 05 Matrix (single --teal 4-step gate) | CEO Decisions | 04 Activity (wall-clock vs bot-hours + KST detail heatmap)

var EXEC_V4C_SVG_NS = 'http://www.w3.org/2000/svg';

function execV4cSvg(tag, attrs, text) {
 const node = document.createElementNS(EXEC_V4C_SVG_NS, tag);
 if (attrs) {
  for (const [k, v] of Object.entries(attrs)) {
   if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
 }
 if (text !== undefined && text !== null) node.textContent = String(text);
 return node;
}

function execV4cAgeBucketLabel(key) {
 const k = execStr(key).toLowerCase();
 if (k === 'lt1h') return execT('<1시간', '<1h');
 if (k === '1_6h') return execT('1-6시간', '1-6h');
 if (k === '6_24h') return execT('6-24시간', '6-24h');
 if (k === '1_3d') return execT('1-3일', '1-3d');
 if (k === 'gt3d') return execT('3일+', '3d+');
 return k;
}

function execV4cOrgDisplayTotal(org) {
 if (!org) return 0;
 if (org.display_total != null) return execNum(org.display_total);
 const openCnt = org.open_count != null
  ? execNum(org.open_count)
  : (execNum(org.in_progress) + execNum(org.review) + execNum(org.queued));
 return execNum(org.window_done) + openCnt;
}

function execV4cOrgQueuedCount(org) {
 if (!org) return 0;
 if (org.queued != null) return execNum(org.queued);
 const openCnt = org.open_count != null
  ? execNum(org.open_count)
  : Math.max(0, execNum(org.window_planned) - execNum(org.window_done));
 return Math.max(0, openCnt - execNum(org.in_progress) - execNum(org.review));
}

// --- Row 1 Card 1: Period Task Completion Trend (Confirmed completed_at ONLY!) ---
function execV4cBuildCompletionLineCard(data) {
 const tasks = (data && data.kpis && data.kpis.tasks) || {};
 const series = tasks.completion_series || {};
 const buckets = Array.isArray(series.buckets) ? series.buckets : [];
 const kpiDoneTotal = execNum(series.kpi_done_total != null ? series.kpi_done_total : (tasks.done_in_window != null ? tasks.done_in_window : series.total_in_window));
 const verifiedTotal = series.verified_total != null
  ? execNum(series.verified_total)
  : (buckets.length ? buckets.reduce((s, b) => s + execNum(b.count), 0) : kpiDoneTotal);
 const unconfirmedCount = series.unconfirmed_count != null
  ? execNum(series.unconfirmed_count)
  : execNum(series.fallback_updated_at_count);

 const winKey = execStr(data && data.window) || execV4State.window || '7d';
 const winPrefix = winKey === '24h'
  ? execT('최근 24시간', 'Rolling 24h')
  : winKey === '30d'
   ? execT('최근 30일', 'Rolling 30d')
   : execT('롤링 7일', 'Rolling 7d');

 const card = execEl('article', 'exec-panel v4c-row1-card v4c-card');
 card.id = 'execV4cCompletionChart';
 card.dataset.v4cChart = 'completion-line';
 card.setAttribute('aria-labelledby', 'execV4cCompletionTitle');

 const head = execEl('div', 'exec-panel-head v4c-row1-head');
 const title = execEl('h2', 'exec-panel-title v4c-row1-title');
 title.id = 'execV4cCompletionTitle';
 title.append(
  execEl('span', 'exec-kicker', '①'),
  document.createTextNode(execT(winPrefix + ' 업무 완료 변화', winPrefix + ' Task Completions')),
 );
 const tagTxt = unconfirmedCount === 0
  ? execT('completed_at 실측 100%', 'completed_at 100%')
  : execT('completed_at 실측', 'completed_at only');
 head.append(title, execEl('span', 'exec-tag is-teal', tagTxt));

 const body = execEl('div', 'v4c-line-split');

 // Left numeric readout: confirmed completed_at total + optional clickable unconfirmed pill
 const left = execEl('div', 'v4c-line-summary');
 const confirmedIds = Array.isArray(tasks.done_confirmed_task_ids)
  ? tasks.done_confirmed_task_ids
  : buckets.flatMap(b => (Array.isArray(b && b.task_ids) ? b.task_ids : []));
 const totalBtn = execEl('button', 'v4c-big-val-btn');
 totalBtn.type = 'button';
 totalBtn.dataset.execKey = 'v4c-done-total';
 totalBtn.dataset.v4cVerifiedTotal = String(verifiedTotal);
 totalBtn.disabled = verifiedTotal === 0;
 totalBtn.setAttribute('aria-label', execT(winPrefix + ' 실측 완료일 기준 ' + verifiedTotal + '건 목록 보기', 'View ' + verifiedTotal + ' completed tasks'));
 totalBtn.append(execEl('strong', 'v4c-big-val exec-kpi-val', verifiedTotal + execT('건', '')));
 totalBtn.addEventListener('click', ev => {
  if (verifiedTotal === 0) return;
  if (verifiedTotal === 1 && confirmedIds.length === 1 && typeof execOpenTaskSafe === 'function') {
   execOpenTaskSafe(confirmedIds[0], ev.currentTarget);
   return;
  }
  execDrill('kpi_tasks', {
   title: execT(winPrefix + ' 완료 업무 목록', winPrefix + ' Completed Tasks'),
   initialTaskFilter: 'done_window',
   confirmedCompletedAt: unconfirmedCount > 0,
   focusSection: 'tasks',
  }, ev.currentTarget);
 });
 left.append(totalBtn);
 left.append(execEl('div', 'v4c-line-sub', execT('실측 완료일 기준 ' + verifiedTotal + '건', 'Confirmed completed_at: ' + verifiedTotal)));

 if (unconfirmedCount > 0) {
  const unconfIds = Array.isArray(series.unconfirmed_task_ids) ? series.unconfirmed_task_ids : [];
  const unconfBtn = execEl(
   'button',
   'v4c-unconfirmed-pill',
   execT('완료일 미확정 ' + unconfirmedCount + '건 별도 (KPI 합계 ' + kpiDoneTotal + '건)', 'Unconfirmed ' + unconfirmedCount + ' sep (KPI ' + kpiDoneTotal + ')'),
  );
  unconfBtn.type = 'button';
  unconfBtn.dataset.execKey = 'v4c-unconfirmed-done';
  unconfBtn.dataset.v4cUnconfirmedBtn = '1';
  unconfBtn.dataset.v4cUnconfirmedCount = String(unconfirmedCount);
  unconfBtn.setAttribute('aria-label', execT(
   '완료일 미확정 ' + unconfirmedCount + '건 별도 목록 열기 (KPI 합계 ' + kpiDoneTotal + '건)',
   'Open ' + unconfirmedCount + ' tasks missing completed_at (KPI total ' + kpiDoneTotal + ')',
  ));
  unconfBtn.addEventListener('click', ev => execDrill('kpi_tasks', {
   title: execT('전사 완료 업무 (완료일 미확정)', 'Completed Tasks (Unconfirmed completed_at)'),
   initialTaskFilter: 'done_window',
   unconfirmedCompletedAt: true,
   focusSection: 'tasks',
   focusTaskId: unconfIds.length === 1 ? unconfIds[0] : null,
  }, ev.currentTarget));
  left.append(unconfBtn);
 } else {
  const lastB = buckets.length ? buckets[buckets.length - 1] : null;
  const firstB = buckets.length ? buckets[0] : null;
  const partialLabels = [];
  if (firstB && firstB.is_partial) partialLabels.push(execStr(firstB.label));
  if (lastB && lastB !== firstB && lastB.is_partial) partialLabels.push(execStr(lastB.label));
  const sub2Text = partialLabels.length
   ? execT(partialLabels.join('·') + ' 부분일 · 실측 0≠공백', partialLabels.join('·') + ' partial · 0≠gap')
   : execT('점 클릭→KST 목록 · 0≠공백', 'Click point · 0≠gap');
  left.append(execEl('div', 'v4c-line-note', sub2Text));
 }
 body.append(left);

 // Right crisp SVG Thin Line Chart + accessible point buttons
 const plotWrap = execEl('div', 'v4c-line-plot');
 plotWrap.dataset.v4cLineBuckets = String(buckets.length);

 if (!buckets.length) {
  plotWrap.append(execEl('p', 'exec-empty-msg', execT('버킷 데이터 없음', 'No buckets')));
 } else {
  const W = 316;
  const H = 80;
  const padL = 28;
  const padR = 12;
  const padT = 14;
  const padB = 18;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const counts = buckets.map(b => execNum(b.count));
  const rawMax = Math.max(...counts, 0);
  const yMax = rawMax <= 2 ? Math.max(2, rawMax) : (rawMax % 2 === 1 ? rawMax + 1 : rawMax);
  const yMid = Math.round(yMax / 2);

  const pts = buckets.map((b, idx) => {
   const x = buckets.length === 1
    ? padL + plotW / 2
    : padL + (plotW * idx) / (buckets.length - 1);
   const y = padT + plotH - (execNum(b.count) / yMax) * plotH;
   return { b, idx, x, y, count: execNum(b.count) };
  });

  const svg = execV4cSvg('svg', {
   class: 'v4c-line-svg',
   viewBox: '0 0 ' + W + ' ' + H,
   'aria-hidden': 'true',
   focusable: 'false',
  });

  for (const [val, lbl, isBase] of [
   [yMax, yMax + execT('건', ''), false],
   [yMid, String(yMid), false],
   [0, '0', true],
  ]) {
   const gy = padT + plotH - (val / yMax) * plotH;
   svg.append(execV4cSvg('line', {
    x1: padL, y1: gy.toFixed(1), x2: W - padR, y2: gy.toFixed(1),
    class: isBase ? 'v4c-axis-base' : 'v4c-axis-grid',
   }));
   svg.append(execV4cSvg('text', {
    x: padL - 4, y: (gy + 3).toFixed(1),
    'text-anchor': 'end',
    class: 'v4c-axis-txt',
   }, lbl));
  }

  for (let i = 0; i < pts.length - 1; i += 1) {
   const p1 = pts[i];
   const p2 = pts[i + 1];
   const isPartialEdge = (i === 0 && Boolean(p1.b.is_partial)) || (i === pts.length - 2 && Boolean(p2.b.is_partial));
   svg.append(execV4cSvg('line', {
    x1: p1.x.toFixed(1), y1: p1.y.toFixed(1),
    x2: p2.x.toFixed(1), y2: p2.y.toFixed(1),
    class: isPartialEdge ? 'v4c-line-seg is-partial' : 'v4c-line-seg',
   }));
  }

  const n = pts.length;
  const xStride = n <= 9 ? 1 : n <= 16 ? 2 : n <= 26 ? 4 : 5;
  const showValLabels = n <= 10;

  for (const p of pts) {
   const isPeak = rawMax > 0 && p.count === rawMax;
   const isPartial = Boolean(p.b.is_partial);
   const r = isPeak ? 3.4 : 2.9;
   svg.append(execV4cSvg('circle', {
    cx: p.x.toFixed(1),
    cy: p.y.toFixed(1),
    r: String(r),
    class: isPartial ? 'v4c-line-dot is-partial' : 'v4c-line-dot',
   }));

   if (showValLabels || isPeak || p.idx === n - 1) {
    svg.append(execV4cSvg('text', {
     x: p.x.toFixed(1),
     y: Math.max(8, p.y - 5).toFixed(1),
     'text-anchor': 'middle',
     class: (isPeak || p.idx === n - 1) ? 'v4c-val-txt is-em' : 'v4c-val-txt',
    }, String(p.count)));
   }

   const showX = (p.idx === 0) || (p.idx === n - 1) || (p.idx % xStride === 0 && (n - 1 - p.idx) >= Math.ceil(xStride * 0.6));
   if (showX) {
    svg.append(execV4cSvg('text', {
     x: p.x.toFixed(1),
     y: String(H - 4),
     'text-anchor': 'middle',
     class: p.idx === n - 1 ? 'v4c-axis-txt is-today' : 'v4c-axis-txt',
    }, execStr(p.b.label)));
   }
  }

  plotWrap.append(svg);

  const ptsLayer = execEl('div', 'v4c-line-pts-layer');
  for (const p of pts) {
   const b = p.b;
   const btn = execEl('button', 'v4c-line-pt-btn' + (b.is_partial ? ' is-partial' : ''));
   btn.type = 'button';
   btn.style.left = ((p.x / W) * 100).toFixed(2) + '%';
   btn.style.top = ((p.y / H) * 100).toFixed(2) + '%';
   btn.dataset.execKey = 'v4c-line-pt:' + execStr(b.key);
   btn.dataset.v4cBucketKey = execStr(b.key);
   btn.dataset.v4cBucketCount = String(p.count);
   btn.dataset.v4cPartial = b.is_partial ? 'true' : 'false';
   btn.dataset.v4cMeasured = b.measured === false ? 'false' : 'true';
   btn.disabled = p.count === 0;
   const lblDesc = execStr(b.short_label || b.label || b.key);
   const zeroNote = p.count === 0 ? execT(' (실측 0건, 미측정 아님)', ' (measured 0, not missing)') : '';
   btn.setAttribute('aria-label', execT(
    lblDesc + ' KST 실측 완료일 ' + p.count + '건' + (b.is_partial ? ' · 부분 구간*' : '') + zeroNote + ' · 클릭하여 목록 열기',
    lblDesc + ' KST confirmed completed_at ' + p.count + (b.is_partial ? ' · partial*' : '') + zeroNote + ' · open tasks',
   ));
   btn.title = lblDesc + ' KST · ' + execT('실측 완료일 ' + p.count + '건', 'confirmed ' + p.count) + (b.is_partial ? ' (*)' : '');
   const bucketTaskIds = Array.isArray(b.task_ids) ? b.task_ids : [];
   btn.addEventListener('click', ev => {
    if (p.count === 0) return;
    if (p.count === 1 && bucketTaskIds.length === 1 && typeof execOpenTaskSafe === 'function') {
     execOpenTaskSafe(bucketTaskIds[0], ev.currentTarget);
     return;
    }
    execDrill('kpi_tasks', {
     title: execT('업무 완료 (' + lblDesc + ' KST · 실측)', 'Completed Tasks (' + lblDesc + ' KST)'),
     initialTaskFilter: 'done_window',
     bucketStart: execStr(b.range_start_iso),
     bucketEnd: execStr(b.range_end_iso),
     bucketLabel: lblDesc,
     dateKst: series.granularity === 'day_kst' ? execStr(b.date_kst || b.key) : '',
     bucketTaskIds,
     focusSection: 'tasks',
    }, ev.currentTarget);
   });
   ptsLayer.append(btn);
  }
  plotWrap.append(ptsLayer);
 }

 body.append(plotWrap);
 card.append(head, body);
 return card;
}

// --- Row 1 Card 2: Current Open Task Composition (SINGLE SVG Donut on entire dashboard!) ---
function execV4cBuildOpenDonutCard(data) {
 const tasks = (data && data.kpis && data.kpis.tasks) || {};
 const inProg = execNum(tasks.in_progress);
 const queued = execNum(tasks.queued);
 const review = execNum(tasks.review);
 const openTotal = inProg + queued + review;
 const overdue = execNum(tasks.overdue);

 const card = execEl('article', 'exec-panel v4c-row1-card v4c-card');
 card.id = 'execV4cOpenDonutChart';
 card.dataset.v4cChart = 'open-donut';
 card.setAttribute('aria-labelledby', 'execV4cDonutTitle');

 const head = execEl('div', 'exec-panel-head v4c-row1-head');
 const title = execEl('h2', 'exec-panel-title v4c-row1-title');
 title.id = 'execV4cDonutTitle';
 title.append(
  execEl('span', 'exec-kicker', '②'),
  document.createTextNode(execT('현재 열린 업무 구성비', 'Open Task Mix')),
 );
 head.append(title, execEl('span', 'exec-tag is-teal', execT('단일 도넛 · ' + openTotal, 'Donut · ' + openTotal)));

 const body = execEl('div', 'v4c-donut-body');

 // Single flat SVG donut (ONLY donut on the entire dashboard), wrapped in #execKpiTasks button
 const r = 27;
 const cx = 37;
 const cy = 37;
 const circ = 2 * Math.PI * r;
 const slices = [
  { key: 'in_progress', label: execT('진행 중', 'In progress'), count: inProg, cls: 'is-prog', ids: Array.isArray(tasks.in_progress_task_ids) ? tasks.in_progress_task_ids : [] },
  { key: 'queued', label: execT('대기', 'Queued'), count: queued, cls: 'is-queued', ids: Array.isArray(tasks.queued_task_ids) ? tasks.queued_task_ids : [] },
  { key: 'review', label: execT('검토 대기', 'Review'), count: review, cls: 'is-review', ids: Array.isArray(tasks.review_task_ids) ? tasks.review_task_ids : [] },
 ];
 const openIds = Array.isArray(tasks.open_task_ids) ? tasks.open_task_ids : [];
 const overdueIds = Array.isArray(tasks.overdue_task_ids) ? tasks.overdue_task_ids : [];

 const donutTrigger = execEl('button', 'v4c-donut-center-btn');
 donutTrigger.type = 'button';
 donutTrigger.id = 'execKpiTasks';
 donutTrigger.dataset.execKey = 'execKpiTasks';
 donutTrigger.disabled = openTotal === 0;
 donutTrigger.setAttribute('aria-label', execT(
  '현재 열린 업무 ' + openTotal + '건 전체 목록 열기: 진행 중 ' + inProg + '건, 대기 ' + queued + '건, 검토 대기 ' + review + '건',
  'Open all ' + openTotal + ' open tasks',
 ));
 donutTrigger.addEventListener('click', ev => {
  if (openTotal === 0) return;
  if (openTotal === 1 && openIds.length === 1 && typeof execOpenTaskSafe === 'function') {
   execOpenTaskSafe(openIds[0], ev.currentTarget);
   return;
  }
  execDrill('kpi_tasks', {
   title: execT('업무 현황 상세', 'Task Breakdown'),
   initialTaskFilter: 'open',
   focusSection: 'tasks',
  }, ev.currentTarget);
 });

 const svg = execV4cSvg('svg', {
  class: 'v4c-donut-svg',
  width: '74',
  height: '74',
  viewBox: '0 0 74 74',
  'aria-hidden': 'true',
  focusable: 'false',
 });
 svg.dataset.v4cDonutSvg = '1';

 const ringGroup = execV4cSvg('g', { transform: 'rotate(-90 ' + cx + ' ' + cy + ')' });
 ringGroup.append(execV4cSvg('circle', {
  cx: String(cx), cy: String(cy), r: String(r),
  class: 'v4c-donut-track',
 }));

 if (openTotal > 0) {
  let accLen = 0;
  for (const s of slices) {
   if (s.count <= 0) continue;
   const segLen = (s.count / openTotal) * circ;
   const arc = execV4cSvg('circle', {
    cx: String(cx),
    cy: String(cy),
    r: String(r),
    class: 'v4c-donut-arc ' + s.cls,
    'stroke-dasharray': segLen.toFixed(2) + ' ' + circ.toFixed(2),
    'stroke-dashoffset': (-accLen).toFixed(2),
   });
   arc.dataset.v4cDonutArc = s.key;
   arc.addEventListener('click', ev => {
    ev.stopPropagation();
    if (s.count === 1 && s.ids.length === 1) {
     if (s.key === 'review' && typeof openExecDecisionDetail === 'function') {
      openExecDecisionDetail('task_review:' + s.ids[0], donutTrigger);
      return;
     }
     if (typeof execOpenTaskSafe === 'function') {
      execOpenTaskSafe(s.ids[0], donutTrigger);
      return;
     }
    }
    execDrill('kpi_tasks', {
     title: execT('열린 업무 · ' + s.label, 'Open Tasks · ' + s.label),
     initialTaskFilter: s.key,
     focusSection: 'tasks',
    }, donutTrigger);
   });
   ringGroup.append(arc);
   accLen += segLen;
  }
 }
 svg.append(ringGroup);
 svg.append(execV4cSvg('text', { x: String(cx), y: '36', 'text-anchor': 'middle', class: 'v4c-donut-total' }, String(openTotal)));
 svg.append(execV4cSvg('text', { x: String(cx), y: '47', 'text-anchor': 'middle', class: 'v4c-donut-sub' }, execT('열린 업무', 'Open')));
 donutTrigger.append(svg);

 // Adjacent interactive 3-row legend + strictly separate overlapping Overdue pill
 const legend = execEl('div', 'v4c-donut-legend');
 for (const s of slices) {
  const pct = openTotal > 0 ? ((s.count / openTotal) * 100).toFixed(1) : '0.0';
  const rowBtn = execEl('button', 'v4c-donut-leg-btn');
  rowBtn.type = 'button';
  rowBtn.dataset.execKey = 'v4c-donut:' + s.key;
  rowBtn.dataset.v4cDonutSlice = s.key;
  rowBtn.dataset.v4cCount = String(s.count);
  rowBtn.dataset.v4cPct = pct;
  rowBtn.disabled = s.count === 0;
  rowBtn.setAttribute('aria-label', execT(
   s.label + ' ' + s.count + '건 (' + pct + '%) · 클릭하여 업무 목록 열기',
   s.label + ' ' + s.count + ' (' + pct + '%) · open tasks',
  ));
  const left = execEl('span', 'v4c-donut-leg-left');
  const dot = execEl('i', 'v4c-dot ' + s.cls);
  dot.setAttribute('aria-hidden', 'true');
  left.append(dot, execEl('span', '', s.label));
  const right = execEl('span', 'v4c-donut-leg-right');
  right.append(execEl('strong', '', s.count + execT('건', '')), execEl('span', 'v4c-donut-pct', pct + '%'));
  rowBtn.append(left, right);
  rowBtn.addEventListener('click', ev => {
   if (s.count === 0) return;
   execDrill('kpi_tasks', {
    title: execT('열린 업무 · ' + s.label, 'Open Tasks · ' + s.label),
    initialTaskFilter: s.key,
    focusSection: 'tasks',
    focusTaskId: s.count === 1 && s.ids.length === 1 ? s.ids[0] : null,
   }, ev.currentTarget);
  });
  legend.append(rowBtn);
 }

 const sepRow = execEl('div', 'v4c-donut-sep');
 sepRow.dataset.v4cOverdueSeparate = '1';
 sepRow.append(execEl('span', 'v4c-donut-sep-lbl', execT('중첩 지연', 'Overdue')));
 const overBtn = execEl('button', 'exec-tag exec-tag-btn ' + (overdue > 0 ? 'is-red' : ''));
 overBtn.type = 'button';
 overBtn.dataset.execKey = 'v4c-donut:overdue';
 overBtn.dataset.v4cDonutOverdue = String(overdue);
 overBtn.disabled = overdue === 0;
 overBtn.textContent = overdue > 0
  ? execT('중첩 지연 ' + overdue + '건 별도', 'Overdue ' + overdue + ' sep')
  : execT('지연 0건', 'Overdue 0');
 overBtn.setAttribute('aria-label', execT('중첩 지연 업무 ' + overdue + '건 별도 목록 열기', 'Open ' + overdue + ' overdue tasks'));
 overBtn.addEventListener('click', ev => {
  if (overdue === 0) return;
  if (overdue === 1 && overdueIds.length === 1 && typeof execOpenTaskSafe === 'function') {
   execOpenTaskSafe(overdueIds[0], ev.currentTarget);
   return;
  }
  execDrill('kpi_tasks', {
   title: execT('기한 초과 업무 (중첩 별도)', 'Overdue Tasks (Separate)'),
   initialTaskFilter: 'overdue',
   focusSection: 'tasks',
  }, ev.currentTarget);
 });
 sepRow.append(overBtn);
 legend.append(sepRow);

 body.append(donutTrigger, legend);
 card.append(head, body);
 return card;
}

// --- Row 1 Card 3: Canonical CEO Decisions Pending + Separate Ops Readout + Live Bot Status ---
function execV4cBuildDecisionsCard(data) {
 const k = (data && data.kpis) || {};
 const decs = k.ceo_decisions || {};
 const bots = k.bots || {};
 const decTotal = execNum(decs.total);
 const apprPending = execNum(decs.approvals_pending);
 const otherDec = Math.max(0, decTotal - apprPending);
 const opsTotal = execNum(decs.operational_alerts);
 const botOnline = execNum(bots.online);
 const botTotal = execNum(bots.total);
 const botWorking = execNum(bots.working_now);

 const card = execEl('article', 'exec-panel v4c-row1-card v4c-card' + (decTotal > 0 ? ' is-warn' : ''));
 card.id = 'execV4cDecisionsCard';
 card.dataset.v4cChart = 'decisions-kpi';
 card.dataset.ceoTotal = String(decTotal);
 card.dataset.opsTotal = String(opsTotal);

 const head = execEl('div', 'exec-panel-head v4c-row1-head');
 const title = execEl('h2', 'exec-panel-title v4c-row1-title exec-kpi-lbl', execT('대표 결정 대기', 'CEO Decisions'));
 if (opsTotal > 0) {
  const firstOpsId = execStr(decs.first_ops_decision_id).trim();
  const opsBtn = execEl('button', 'exec-tag exec-tag-btn', execT('운영 이슈 ' + opsTotal, 'Ops ' + opsTotal));
  opsBtn.type = 'button';
  opsBtn.dataset.execKey = 'execKpiOpsIssues';
  opsBtn.setAttribute('aria-label', execT('봇 운영 이슈 ' + opsTotal + '건 별도 목록 열기', 'Open ' + opsTotal + ' bot ops issues'));
  opsBtn.addEventListener('click', ev => {
   if (opsTotal === 1 && firstOpsId && typeof openExecDecisionDetail === 'function') {
    openExecDecisionDetail(firstOpsId, ev.currentTarget);
    return;
   }
   if (typeof openExecDecisionList === 'function') {
    openExecDecisionList({ lane: 'ops', dedup: true, status: 'open' }, ev.currentTarget);
   } else {
    execDrill('kpi_decisions', { title: execT('담당 봇 · 운영 이슈', 'Bot / Ops Issues'), lane: 'ops' }, ev.currentTarget);
   }
  });
  head.append(title, opsBtn);
 } else {
  head.append(title, execEl('span', 'v4c-row1-meta', execT('운영 이슈 0', 'Ops 0')));
 }

 const body = execEl('div', 'v4c-stat-body');
 const decList = Array.isArray(data && data.decisions) ? data.decisions : [];
 const decBtn = execEl('button', 'v4c-big-val-btn');
 decBtn.type = 'button';
 decBtn.id = 'execKpiDecisions';
 decBtn.dataset.execKey = 'execKpiDecisions';
 decBtn.disabled = decTotal === 0;
 decBtn.setAttribute('aria-label', execT('대표 결정 대기 ' + decTotal + '건 상세 열기', 'Open ' + decTotal + ' pending CEO decisions'));
 decBtn.append(execEl('strong', 'v4c-big-val exec-kpi-val' + (decTotal > 0 ? ' is-warn' : ''), decTotal + execT('건', '')));
 decBtn.addEventListener('click', ev => {
  if (decTotal === 0) return;
  if (decTotal === 1 && decList.length === 1 && typeof execHandleDecisionAction === 'function') {
   execHandleDecisionAction(decList[0], ev.currentTarget);
   return;
  }
  if (typeof openExecDecisionList === 'function') {
   openExecDecisionList({ lane: 'ceo', dedup: true, status: 'open' }, ev.currentTarget);
  } else {
   execDrill('kpi_decisions', { title: execT('대표님이 지금 결정할 일', 'CEO Decisions Needed') }, ev.currentTarget);
  }
 });

 const decSub = execEl('div', 'v4c-stat-sub', execT(
  '승인 ' + apprPending + ' · 질문·안건 ' + otherDec,
  'Approvals ' + apprPending + ' · Items ' + otherDec,
 ));

 const actByBot = Array.isArray(data && data.activity_time && data.activity_time.by_bot) ? data.activity_time.by_bot : [];
 const botBtn = execEl('button', 'v4c-inline-bot-btn');
 botBtn.type = 'button';
 botBtn.id = 'execKpiBots';
 botBtn.dataset.execKey = 'execKpiBots';
 botBtn.disabled = botTotal === 0;
 botBtn.setAttribute('aria-label', execT('봇 실행 상태 상세 열기: 온라인 ' + botOnline + ' / 전체 ' + botTotal, 'Open bot status details'));
 botBtn.append(
  execEl('span', 'v4c-inline-bot-lbl', execT('봇 온라인', 'Bots online')),
  execEl('strong', 'exec-num' + (botOnline > 0 ? ' is-teal-txt' : ''), botOnline + ' / ' + botTotal + (botWorking > 0 ? execT(' (실행 ' + botWorking + ')', ' (' + botWorking + ' work)') : '')),
 );
 botBtn.addEventListener('click', ev => {
  if (botTotal === 0) return;
  if (botTotal === 1 && actByBot.length === 1) {
   execDrill('activity_bot', { bot: actByBot[0], peerId: actByBot[0].peer_id }, ev.currentTarget);
   return;
  }
  execDrill('kpi_bots', { title: execT('봇 실행 상태 · 활동 시간', 'Bot Execution & Activity') }, ev.currentTarget);
 });

 body.append(decBtn, decSub, botBtn);
 card.append(head, body);
 return card;
}

// Format sub-0.05h nonzero durations truthfully (never round nonzero ms to "0h").
function execV4cFormatDuration(hoursVal, rawMsVal) {
 const hasMs = rawMsVal !== undefined && rawMsVal !== null && Number.isFinite(Number(rawMsVal));
 if (hasMs) {
  const ms = Math.max(0, Number(rawMsVal));
  if (ms === 0) return '0h';
  if (ms < 60000) return Math.max(1, Math.round(ms / 1000)) + execT('초', 's');
  if (ms < 180000) return Math.max(1, Math.round(ms / 60000)) + execT('분', 'm');
  return (Math.round((ms / 3600000) * 10) / 10) + 'h';
 }
 const h = execNum(hoursVal);
 if (h === 0) return '0h';
 if (h > 0 && h < 0.05) return '<0.1h';
 return h + 'h';
}

function execV4cHasZeroDenominator(act) {
 const a = act || {};
 if (a.denominator_bot_ms !== undefined && a.denominator_bot_ms !== null) {
  return Number(a.denominator_bot_ms) <= 0;
 }
 return execNum(a.denominator_bot_hours) <= 0 && !a.has_history;
}

// --- Row 1 Card 4: Observed Utilization (Wall-Clock vs Bot-Hours Honest Gate) ---
function execV4cBuildUtilizationCard(data) {
 const act = (data && data.activity_time) || {};
 const winKey = execStr(data && data.window) || execV4State.window || '7d';
 const winTag = winKey === '24h' ? '24h' : winKey === '30d' ? execT('30일', '30d') : execT('7일', '7d');
 const zeroDenom = execV4cHasZeroDenominator(act);
 const measured = Boolean(!zeroDenom && act.has_history && act.utilization_pct !== null && act.utilization_pct !== undefined);
 const valStr = measured ? (Math.round(Number(act.utilization_pct)) + '%') : execT('미측정', 'Unmeasured');
 const covPct = execNum(act.coverage_pct);
 const wallStr = execV4cFormatDuration(act.wall_clock_observed_hours, act.wall_clock_observed_ms);
 const obsBotStr = execV4cFormatDuration(act.observed_bot_hours, act.observed_bot_ms);
 const denomBotStr = execV4cFormatDuration(act.denominator_bot_hours, act.denominator_bot_ms);
 const botCnt = execNum(act.bot_count || (Array.isArray(act.by_bot) ? act.by_bot.length : (data && data.kpis && data.kpis.bots ? data.kpis.bots.total : 0)));

 const card = execEl('article', 'exec-panel v4c-row1-card v4c-card');
 card.id = 'execV4cUtilizationCard';
 card.dataset.v4cChart = 'utilization-kpi';

 const head = execEl('div', 'exec-panel-head v4c-row1-head');
 const title = execEl('h2', 'exec-panel-title v4c-row1-title exec-kpi-lbl', execT('관측 가동률 (' + winTag + ')', 'Observed Util (' + winTag + ')'));
 head.append(title, execEl('span', 'v4c-row1-meta', zeroDenom ? execT('관측 미측정', 'Unmeasured') : execT('관측률 ' + covPct + '%', 'Cov ' + covPct + '%')));

 const body = execEl('div', 'v4c-stat-body');
 const utilBtn = execEl('button', 'v4c-big-val-btn');
 utilBtn.type = 'button';
 utilBtn.id = 'execKpiUtilization';
 utilBtn.dataset.execKey = 'execKpiUtilization';
 utilBtn.disabled = zeroDenom && botCnt === 0;
 utilBtn.setAttribute('aria-label', execT('관측 가동률 ' + valStr + ' · 활동 시간 상세 열기', 'Observed utilization ' + valStr + ' · open activity detail'));
 utilBtn.append(execEl('strong', 'v4c-big-val exec-kpi-val' + (measured ? ' is-teal' : ' is-muted-val'), valStr));
 utilBtn.addEventListener('click', ev => {
  if (zeroDenom && botCnt === 0) return;
  execDrill('kpi_bots', { title: execT('봇 활동 시간 · 관측 가동률', 'Bot Activity & Utilization') }, ev.currentTarget);
 });

 const wallSub = execEl('div', 'v4c-stat-sub', zeroDenom
  ? execT('벽시계 수집 미측정 (' + botCnt + '봇)', 'Wall-clock unmeasured (' + botCnt + ' bots)')
  : execT('벽시계 수집 ' + wallStr + ' (' + botCnt + '봇)', 'Wall-clock ' + wallStr + ' (' + botCnt + ' bots)'));
 const botHSub = execEl('div', 'v4c-stat-sub', zeroDenom
  ? execT('봇·시간 분모 없음 (미측정)', 'No bot-hour denominator (unmeasured)')
  : execT('합산 ' + obsBotStr + ' / ' + denomBotStr + ' (봇·시간)', 'Sum ' + obsBotStr + ' / ' + denomBotStr + ' (bot-time)'));

 body.append(utilBtn, wallSub, botHSub);
 card.append(head, body);
 return card;
}

// --- Unified Row 1: ONE Equal-Height 4-Card Strip (replaces legacy 6-KPI + separate Charts row) ---
function execV4cBuildUnifiedRow1(data) {
 const row = execEl('section', 'v4c-row1');
 row.id = 'execKpiStrip';
 row.dataset.v4cRow1 = 'unified-4card';
 row.setAttribute('role', 'region');
 row.setAttribute('aria-label', execT('전사 핵심 지표 및 추이', 'Executive KPIs & Trends'));
 row.append(
  execV4cBuildCompletionLineCard(data),
  execV4cBuildOpenDonutCard(data),
  execV4cBuildDecisionsCard(data),
  execV4cBuildUtilizationCard(data),
 );
 return row;
}

// --- Chart ③: 01 Org Absolute-Scaled Horizontal Stacked Bars ---
function execV4cBuildOrgStackedTable(data, expanded) {
 const orgs = Array.isArray(data.orgs) ? data.orgs : [];
 const winTag = data.window === '24h' ? '24h' : data.window === '30d' ? '30일' : '7일';
 const maxDisplayTotal = Math.max(1, ...orgs.map(execV4cOrgDisplayTotal));

 const wrap = execEl('div', 'v4c-org-wrap');
 wrap.dataset.v4cChart = 'org-stacked-bars';

 const legend = execEl('div', 'v4c-legend');
 for (const [cls, lbl] of [
  ['is-done', execT('완료(' + winTag + ')', 'Done(' + winTag + ')')],
  ['is-prog', execT('진행', 'Active')],
  ['is-review', execT('검토', 'Review')],
  ['is-queued', execT('대기', 'Queued')],
 ]) {
  const item = execEl('span', 'v4c-lg-item');
  const sw = execEl('i', 'v4c-sw ' + cls);
  sw.setAttribute('aria-hidden', 'true');
  item.append(sw, document.createTextNode(lbl));
  legend.append(item);
 }
 legend.append(execEl('span', 'v4c-lg-note', execT('최대(' + maxDisplayTotal + ') 비례', 'Max(' + maxDisplayTotal + ') scale')));
 wrap.append(legend);

 const scroll = execEl('div', 'exec-table-scroll');
 const table = execEl('table', 'exec-table v4c-org-table');
 const thead = document.createElement('thead');
 const hr = document.createElement('tr');
 for (const [lbl, w, align] of [
  [execT('조직', 'Org'), '23%', ''],
  [execT('봇', 'Bots'), '9%', 'center'],
  [execT('규모 비례 분포 + 건수', 'Volume-Scaled Mix'), '50%', ''],
  [execT('경고', 'Warn'), '18%', 'right'],
 ]) {
  const th = execEl('th', '', lbl);
  th.style.width = w;
  if (align) th.style.textAlign = align;
  hr.append(th);
 }
 thead.append(hr);

 const tbody = document.createElement('tbody');
 const rowsToShow = expanded ? orgs : orgs.slice(0, 6);
 for (const org of rowsToShow) {
  const tr = document.createElement('tr');
  const orgKey = org.id == null ? 'unassigned' : String(org.id);
  const done = execNum(org.window_done);
  const inProg = execNum(org.in_progress);
  const rev = execNum(org.review);
  const queued = execV4cOrgQueuedCount(org);
  const displayTotal = execV4cOrgDisplayTotal(org);
  const scalePct = maxDisplayTotal > 0 ? Math.min(100, (displayTotal / maxDisplayTotal) * 100) : 0;

  const tdName = document.createElement('td');
  const nameBtn = execCellBtn('exec-row-btn', org.name + ' ' + execT('조직 상세 보기', 'open org details'), 'org-row:' + orgKey, 'org-name', trig => execDrill('org_detail', { org }, trig));
  nameBtn.append(execEl('span', 'exec-cell-title', org.name));
  tdName.append(nameBtn);

  const tdBots = document.createElement('td');
  tdBots.style.textAlign = 'center';
  const orgBotCnt = execNum(org.bot_count);
  const orgBotIds = Array.isArray(org.bot_ids) ? org.bot_ids : [];
  const botBtn = execCellBtn('exec-cell-btn exec-cell-btn--num exec-num', org.name + ' ' + execT('소속 봇 ' + orgBotCnt + '개 보기', 'open ' + orgBotCnt + ' bots'), 'org-bots:' + orgKey, 'org-bots', trig => {
   if (orgBotCnt === 0) return;
   execDrill('org_detail', { org, focusSection: 'bots', focusBotId: orgBotCnt === 1 && orgBotIds.length === 1 ? orgBotIds[0] : '' }, trig);
  });
  botBtn.disabled = orgBotCnt === 0;
  botBtn.textContent = String(orgBotCnt);
  tdBots.append(botBtn);

  const tdBar = document.createElement('td');
  const barBox = execEl('div', 'v4c-org-bar-box');
  const track = execEl('div', 'v4c-stack-outer');
  track.dataset.v4cOrgBar = orgKey;
  track.dataset.v4cDisplayTotal = String(displayTotal);
  track.dataset.v4cScalePct = scalePct.toFixed(1);

  const orgTaskIdsByFilter = {
   done_window: Array.isArray(org.window_done_task_ids) ? org.window_done_task_ids : [],
   in_progress: Array.isArray(org.in_progress_task_ids) ? org.in_progress_task_ids : [],
   review: Array.isArray(org.review_task_ids) ? org.review_task_ids : [],
   queued: Array.isArray(org.queued_task_ids) ? org.queued_task_ids : [],
   overdue: Array.isArray(org.overdue_task_ids) ? org.overdue_task_ids : [],
  };

  const openOrgTaskBucket = (filterKey, cnt, trig) => {
   if (cnt === 0) return;
   const ids = orgTaskIdsByFilter[filterKey] || [];
   if (cnt === 1 && ids.length === 1) {
    if (filterKey === 'review' && typeof openExecDecisionDetail === 'function') {
     openExecDecisionDetail('task_review:' + ids[0], trig);
     return;
    }
    if (typeof execOpenTaskSafe === 'function') {
     execOpenTaskSafe(ids[0], trig);
     return;
    }
   }
   execDrill('org_detail', { org, initialTaskFilter: filterKey, focusSection: 'tasks' }, trig);
  };

  if (displayTotal > 0) {
   const inner = execEl('div', 'v4c-stack-inner');
   inner.style.width = Math.max(4, scalePct).toFixed(1) + '%';
   for (const [segFilter, segCnt, segCls, segLbl] of [
    ['done_window', done, 'is-done', execT('완료', 'Done')],
    ['in_progress', inProg, 'is-prog', execT('진행', 'Active')],
    ['review', rev, 'is-review', execT('검토', 'Review')],
    ['queued', queued, 'is-queued', execT('대기', 'Queued')],
   ]) {
    if (segCnt <= 0) continue;
    const segBtn = execEl('button', 'v4c-stack-seg ' + segCls);
    segBtn.type = 'button';
    segBtn.style.width = ((segCnt / displayTotal) * 100).toFixed(2) + '%';
    segBtn.dataset.execKey = 'org-seg:' + orgKey + ':' + segFilter;
    segBtn.dataset.v4cOrgSeg = segFilter;
    segBtn.setAttribute('aria-label', org.name + ' ' + segLbl + ' ' + segCnt + execT('건 상세 보기', ' tasks'));
    segBtn.title = org.name + ' · ' + segLbl + ' ' + segCnt + execT('건', '');
    segBtn.addEventListener('click', ev => {
     const ids = orgTaskIdsByFilter[segFilter] || [];
     execDrill('org_detail', {
      org,
      initialTaskFilter: segFilter,
      focusSection: 'tasks',
      focusTaskId: segCnt === 1 && ids.length === 1 ? ids[0] : null,
     }, ev.currentTarget);
    });
    inner.append(segBtn);
   }
   track.append(inner);
  }

  const countsRow = execEl('div', 'v4c-org-counts');
  countsRow.append(execEl('strong', 'v4c-org-tot', execT('총 ' + displayTotal, 'Tot ' + displayTotal)));

  // Never silently convert 0 completed into 'all'!
  const doneBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT(winTag + ' 완료 ' + done + '건 보기', winTag + ' done ' + done), 'org-done:' + orgKey, 'org-done', trig => openOrgTaskBucket('done_window', done, trig));
  doneBtn.dataset.execFilter = 'done_window';
  doneBtn.disabled = done === 0;
  doneBtn.textContent = execT('완 ' + done, 'D ' + done);

  const progBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT('진행 중 업무 ' + inProg + '건 보기', 'in-progress tasks (' + inProg + ')'), 'org-inprog:' + orgKey, 'org-in-progress', trig => openOrgTaskBucket('in_progress', inProg, trig));
  progBtn.disabled = inProg === 0;
  progBtn.textContent = execT('진 ' + inProg, 'A ' + inProg);

  const revBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT('검토 대기 업무 ' + rev + '건 보기', 'review tasks (' + rev + ')'), 'org-review:' + orgKey, 'org-review', trig => openOrgTaskBucket('review', rev, trig));
  revBtn.disabled = rev === 0;
  revBtn.textContent = execT('검 ' + rev, 'R ' + rev);

  const qBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT('대기 업무 ' + queued + '건 보기', 'queued tasks (' + queued + ')'), 'org-queued:' + orgKey, 'org-queued', trig => openOrgTaskBucket('queued', queued, trig));
  qBtn.disabled = queued === 0;
  qBtn.textContent = execT('대 ' + queued, 'Q ' + queued);

  countsRow.append(doneBtn, progBtn, revBtn, qBtn);
  barBox.append(track, countsRow);
  tdBar.append(barBox);

  const tdSt = document.createElement('td');
  tdSt.style.textAlign = 'right';
  const stInfo = execOrgStatusTag(org);
  const orgBadge = execStr(org.status_badge);
  const overdueCnt = execNum(org.overdue);
  const blockedCnt = execNum(org.blocked);
  const blockedBots = Array.isArray(org.blocked_bot_ids) ? org.blocked_bot_ids : [];
  const isNormalStatus = orgBadge !== 'delayed' && orgBadge !== 'waiting' && orgBadge !== 'blocked' && orgBadge !== 'unassigned';
  const stBtn = execCellBtn('exec-tag exec-tag-btn' + (stInfo.cls ? ' ' + stInfo.cls : ''), org.name + ' ' + execT('상태 ' + stInfo.text + ' 원인 및 조치 보기', 'status ' + stInfo.text + ' cause & action'), 'org-status:' + orgKey, 'org-status', trig => {
   if (isNormalStatus) return;
   if (orgBadge === 'delayed') {
    if (overdueCnt === 1 && orgTaskIdsByFilter.overdue.length === 1 && typeof execOpenTaskSafe === 'function') {
     execOpenTaskSafe(orgTaskIdsByFilter.overdue[0], trig);
     return;
    }
    execDrill('org_detail', { org, initialTaskFilter: 'overdue', focusSection: 'tasks' }, trig);
    return;
   }
   if (orgBadge === 'waiting') {
    if (rev === 1 && orgTaskIdsByFilter.review.length === 1 && typeof openExecDecisionDetail === 'function') {
     openExecDecisionDetail('task_review:' + orgTaskIdsByFilter.review[0], trig);
     return;
    }
    execDrill('org_detail', { org, initialTaskFilter: 'review', focusSection: 'tasks' }, trig);
    return;
   }
   if (orgBadge === 'blocked') {
    if (blockedCnt === 1 && blockedBots.length === 1 && typeof openExecBotDeliveryDrawer === 'function') {
     openExecBotDeliveryDrawer({ botId: blockedBots[0] }, trig);
     return;
    }
    execDrill('org_detail', { org, initialTaskFilter: overdueCnt > 0 ? 'overdue' : 'all', focusSection: 'bots' }, trig);
    return;
   }
   execDrill('org_detail', { org, initialTaskFilter: 'all', focusSection: 'tasks' }, trig);
  });
  stBtn.disabled = isNormalStatus;
  stBtn.textContent = stInfo.text;
  tdSt.append(stBtn);

  tr.append(tdName, tdBots, tdBar, tdSt);
  tbody.append(tr);
 }

 const sumDone = orgs.reduce((s, o) => s + execNum(o.window_done), 0);
 const sumInProg = orgs.reduce((s, o) => s + execNum(o.in_progress), 0);
 const sumRev = orgs.reduce((s, o) => s + execNum(o.review), 0);
 const sumQueued = orgs.reduce((s, o) => s + execV4cOrgQueuedCount(o), 0);
 const sumOpen = sumInProg + sumRev + sumQueued;
 const sumDisplay = sumDone + sumOpen;
 const sumOverdue = orgs.reduce((s, o) => s + execNum(o.overdue), 0);

 const tfoot = document.createElement('tfoot');
 const fr = execEl('tr', 'v4c-org-sum-row');
 fr.dataset.v4cOrgSumRow = '1';
 const fLbl = execEl('td', '', '');
 fLbl.colSpan = 2;
 fLbl.append(
  execEl('strong', '', execT('표시 합계', 'Display Sum')),
  execEl('span', 'v4c-sum-sub', execT('기간 완료 + 현재 열린', 'Done + Open')),
 );
 const fNums = execEl('td', 'v4c-sum-nums', execT(
  '총 ' + sumDisplay + ' · 완 ' + sumDone + '(=①) · 진 ' + sumInProg + '·검 ' + sumRev + '·대 ' + sumQueued + '(=② ' + sumOpen + ')',
  'Sum ' + sumDisplay + ' · Done ' + sumDone + ' (=①) · Open ' + sumOpen + ' (=②)',
 ));
 const fWarn = execEl('td', 'v4c-sum-warn', execT('지연 ' + sumOverdue, 'Late ' + sumOverdue));
 fWarn.style.textAlign = 'right';
 fr.append(fLbl, fNums, fWarn);
 tfoot.append(fr);

 table.append(thead, tbody, tfoot);
 scroll.append(table);
 wrap.append(scroll);
 return wrap;
}

// --- Chart ④: 02 Business Result vs Target (Compact 1-Row Horizontal Bullet Grid) ---
function execV4cBuildMiniSparkline(readings) {
 const W = 46;
 const H = 16;
 const pad = 2;
 const vals = readings.map(r => Number(r.value)).filter(Number.isFinite);
 if (vals.length < 3) return null;
 const minV = Math.min(...vals);
 const maxV = Math.max(...vals);
 const span = maxV - minV || 1;
 const pts = vals.map((v, idx) => {
  const x = pad + ((W - pad * 2) * idx) / (vals.length - 1);
  const y = pad + (H - pad * 2) - ((v - minV) / span) * (H - pad * 2);
  return [x, y];
 });
 const svg = execV4cSvg('svg', {
  class: 'v4c-mini-spark',
  width: String(W),
  height: String(H),
  viewBox: '0 0 ' + W + ' ' + H,
  role: 'img',
  'aria-label': execT('최근 ' + vals.length + '회 측정 추이', 'Last ' + vals.length + ' readings trend'),
 });
 svg.dataset.v4cSparkline = 'rendered';
 svg.append(execV4cSvg('polyline', {
  class: 'v4c-mini-spark-line',
  points: pts.map(([x, y]) => x.toFixed(1) + ',' + y.toFixed(1)).join(' '),
 }));
 const last = pts[pts.length - 1];
 svg.append(execV4cSvg('circle', {
  cx: last[0].toFixed(1),
  cy: last[1].toFixed(1),
  r: '2',
  class: 'v4c-mini-spark-dot',
 }));
 return svg;
}

function execV4cBuildBusinessBullets(data, expanded) {
 const businesses = Array.isArray(data.businesses) ? data.businesses : [];
 const wrap = execEl('div', 'v4c-biz-wrap');
 wrap.dataset.v4cChart = 'biz-bullets';

 const legend = execEl('div', 'v4c-legend');
 const swActual = execEl('span', 'v4c-lg-item');
 const swBox = execEl('i', 'v4c-sw is-done');
 swBox.setAttribute('aria-hidden', 'true');
 swActual.append(swBox, document.createTextNode(execT('실적', 'Actual')));
 legend.append(
  swActual,
  execEl('span', 'v4c-lg-item', execT('| 확정 목표선', '| Confirmed target')),
  execEl('span', 'v4c-lg-item', execT('↓ 감소 목표', '↓ Lower better')),
  execEl('span', 'v4c-lg-note', execT('3회+ 추이선', '>=3 spark')),
 );
 wrap.append(legend);

 const list = execEl('div', 'v4c-biz-list');
 const rowsToShow = expanded ? businesses : businesses.slice(0, 6);

 for (const biz of rowsToShow) {
  const measures = Array.isArray(biz.measures) ? biz.measures : [];
  const primary = measures[0] || {};
  const better = (primary.better || biz.better) === 'down' ? 'down' : 'up';
  const dirArrow = better === 'down' ? '↓' : '↑';
  const curVal = biz.current_value != null ? Number(biz.current_value) : (primary.current_value != null ? Number(primary.current_value) : null);
  const hasVal = curVal !== null && Number.isFinite(curVal);
  const tgtVal = biz.target_value != null ? Number(biz.target_value) : (primary.target_value != null ? Number(primary.target_value) : null);
  const targetState = execStr(primary.target_state || biz.target_state).toLowerCase();
  const targetConfirmed = primary.target_confirmed === true || biz.target_confirmed === true || (tgtVal !== null && Number.isFinite(tgtVal) && targetState === 'confirmed');
  const unitLabel = execStr(primary.unit_label || biz.unit_label);
  const nativeWin = execStr(primary.window || biz.measure_window);
  const nativeWinLabel = nativeWin ? execMeasureWindowLabel(nativeWin) : '';
  const readingCount = execNum(primary.reading_count != null ? primary.reading_count : biz.reading_count);
  const recentReadings = Array.isArray(primary.recent_readings) ? primary.recent_readings : (Array.isArray(biz.recent_readings) ? biz.recent_readings : []);
  const isOverBad = targetConfirmed && hasVal && better === 'down' && curVal > tgtVal;

  const item = execEl('div', 'v4c-biz-item');
  item.dataset.v4cBizId = String(biz.id);

  // Col 1: Business name + measure + native window + ↑/↓
  const nameBtn = execCellBtn('exec-row-btn v4c-biz-name-btn', biz.name + ' ' + execT('사업 상세 보기', 'open business details'), 'biz-row:' + biz.id, 'biz-name', trig => execDrill('business_detail', { business: biz }, trig));
  const titleLine = execEl('span', 'v4c-biz-title-line');
  titleLine.append(execEl('span', 'exec-cell-title', biz.name));
  const dirBadge = execEl('span', 'v4c-dir-badge' + (better === 'down' ? ' is-down' : ''), dirArrow);
  dirBadge.dataset.v4cBetter = better;
  dirBadge.setAttribute('aria-label', better === 'down' ? execT('낮을수록 양호', 'Lower is better') : execT('높을수록 양호', 'Higher is better'));
  titleLine.append(dirBadge);
  const measSub = [biz.measure_name || biz.goal || execT('목표 미입력', 'No goal'), nativeWinLabel ? ('(' + nativeWinLabel + ')') : ''].filter(Boolean).join(' ');
  nameBtn.append(titleLine, execEl('span', 'exec-cell-sub v4c-biz-sub', measSub));

  // Col 2: Bullet track + >=3 sparkline gate + readout
  const curStr = hasVal ? execFormatNumber(curVal, unitLabel) : execT('미측정', 'Unmeasured');
  const tgtStr = targetConfirmed
   ? ((better === 'down' ? '≤ ' : execT('목표 ', 'Tgt ')) + execFormatNumber(tgtVal, unitLabel) + ' ' + dirArrow)
   : execT('목표 미확정', 'Unconfirmed');
  const resBtn = execCellBtn(
   'exec-cell-btn exec-cell-btn--block v4c-bullet-btn',
   biz.name + ' ' + execT('실적 ' + curStr + ' / ' + tgtStr + ' · 측정 상세 보기', 'actual ' + curStr + ' / ' + tgtStr),
   'biz-result:' + biz.id,
   'biz-result',
   trig => execDrill('business_detail', { business: biz, focusSection: 'measures' }, trig),
  );
  resBtn.dataset.v4cChart = 'biz-bullet';
  resBtn.dataset.v4cBetter = better;
  resBtn.dataset.v4cTargetConfirmed = targetConfirmed ? 'true' : 'false';

  const bulletRow = execEl('div', 'v4c-bullet-row');
  const trackWrap = execEl('div', 'v4c-bullet-track-wrap');
  if (targetConfirmed && tgtVal > 0) {
   const maxVal = Math.max(tgtVal * 1.25, hasVal ? curVal * 1.08 : 0, 1);
   const targetPct = Math.min(90, Math.max(14, (tgtVal / maxVal) * 100));
   const fillPct = hasVal ? Math.min(100, Math.max(curVal > 0 ? 3 : 0, (curVal / maxVal) * 100)) : 0;
   const track = execEl('div', 'v4c-bullet-track' + (better === 'down' ? ' is-down' : ''));
   track.setAttribute('aria-hidden', 'true');
   if (better === 'down') {
    const goodZ = execEl('span', 'v4c-bullet-zone-good');
    goodZ.style.width = targetPct.toFixed(1) + '%';
    const overZ = execEl('span', 'v4c-bullet-zone-over');
    overZ.style.left = targetPct.toFixed(1) + '%';
    overZ.style.width = (100 - targetPct).toFixed(1) + '%';
    track.append(goodZ, overZ);
   }
   const fill = execEl('span', 'v4c-bullet-fill' + (isOverBad ? ' is-over' : ''));
   fill.style.width = fillPct.toFixed(1) + '%';
   const tgtLine = execEl('span', 'v4c-bullet-target');
   tgtLine.style.left = targetPct.toFixed(1) + '%';
   tgtLine.dataset.v4cTargetLine = '1';
   track.append(fill, tgtLine);
   trackWrap.append(track);
  } else {
   const unconf = execEl('span', 'v4c-bullet-unconfirmed', execT('목표 미확정·생략', 'Target omitted'));
   unconf.dataset.v4cTargetOmitted = '1';
   trackWrap.append(unconf);
  }

  const trendBox = execEl('div', 'v4c-bullet-trend');
  const spark = readingCount >= 3 ? execV4cBuildMiniSparkline(recentReadings) : null;
  if (spark) {
   trendBox.append(spark);
  } else {
   const gateLbl = execEl('span', 'v4c-reading-gate', execT(readingCount + '회', readingCount + 'x'));
   gateLbl.dataset.v4cSparkline = 'gated';
   trendBox.append(gateLbl);
  }

  const numBox = execEl('div', 'v4c-bullet-readout');
  numBox.append(
   execEl('strong', 'exec-num' + (isOverBad ? ' is-over-txt' : ''), curStr),
   execEl('span', 'v4c-bullet-tgt-txt', tgtStr),
  );

  bulletRow.append(trackWrap, trendBox, numBox);
  resBtn.append(bulletRow);

  // Col 3: Compact status + inline steps/due buttons (preserves all cell contracts!)
  const sideCol = execEl('div', 'v4c-biz-side');
  const stInfo = execBizStatusTag(biz);
  const bizStSec = biz.status === 'warning'
   ? ((biz.target_by || biz.review_at) ? 'schedule' : 'measures')
   : 'status';
  const stBtn = execCellBtn('exec-tag exec-tag-btn' + (stInfo.cls ? ' ' + stInfo.cls : ''), biz.name + ' ' + execT('상태 ' + stInfo.text + ' 원인 및 조치 보기', 'status ' + stInfo.text + ' reason & action'), 'biz-status:' + biz.id, 'biz-status', trig => execDrill('business_detail', { business: biz, focusSection: bizStSec }, trig));
  stBtn.textContent = stInfo.text;

  const linksRow = execEl('div', 'v4c-biz-links');
  const steps = biz.task_steps || {};
  const stepsTotal = execNum(steps.total);
  const stepsIds = Array.isArray(steps.linked_task_ids) ? steps.linked_task_ids : [];
  const stepsLinked = Boolean(steps.linked && stepsTotal > 0);
  const stepsBtn = execCellBtn(
   'v4c-cnt-btn',
   biz.name + ' ' + (stepsLinked ? execT('연결 작업 단계 ' + execNum(steps.done) + '/' + stepsTotal + ' 보기', 'linked steps') : execT('작업 단계 미연결 (0건)', 'unlinked steps (0)')),
   'biz-steps:' + biz.id,
   'biz-steps',
   trig => {
    if (!stepsLinked) return;
    if (stepsTotal === 1 && stepsIds.length === 1 && typeof execOpenTaskSafe === 'function') {
     execOpenTaskSafe(stepsIds[0], trig);
     return;
    }
    execDrill('business_detail', { business: biz, focusSection: 'steps' }, trig);
   },
  );
  stepsBtn.disabled = !stepsLinked;
  stepsBtn.textContent = stepsLinked
   ? (execNum(steps.done) + '/' + stepsTotal)
   : execT('미연결', '0');

  const dueTxt = execShortDateKst(biz.target_by || biz.review_at) || '-';
  const dueBtn = execCellBtn(
   'v4c-cnt-btn',
   biz.name + ' ' + execT('기한 및 평가 일정 ' + dueTxt + ' 보기', 'due ' + dueTxt),
   'biz-due:' + biz.id,
   'biz-due',
   trig => {
    if (dueTxt === '-') return;
    execDrill('business_detail', { business: biz, focusSection: 'schedule' }, trig);
   },
  );
  dueBtn.disabled = dueTxt === '-';
  dueBtn.textContent = dueTxt;
  linksRow.append(stepsBtn, dueBtn);
  sideCol.append(stBtn, linksRow);

  item.append(nameBtn, resBtn, sideCol);
  list.append(item);
 }

 wrap.append(list);
 return wrap;
}

// --- Chart ⑤: 03 Ops 5-Bucket Queue Age Histogram (with snapshot age_as_of boundary) ---
function execV4cBuildOpsAgeHistogram(data) {
 const ops = (data && data.operations) || {};
 const hist = ops.queue_age_histogram || null;
 const asOfIso = execStr((hist && (hist.as_of_iso || hist.snapshot_at)) || (data && data.snapshot_at) || '');
 const defaultDefs = [
  { key: 'lt1h', label: '<1시간' },
  { key: '1_6h', label: '1-6시간' },
  { key: '6_24h', label: '6-24시간' },
  { key: '1_3d', label: '1-3일' },
  { key: 'gt3d', label: '3일+' },
 ];
 const emptyBuckets = () => defaultDefs.map(d => ({ key: d.key, label: d.label, count: 0 }));

 const human = (hist && hist.human) || { total: execNum(ops.snapshot && ops.snapshot.human_unread_total), buckets: emptyBuckets() };
 const bot = (hist && hist.bot) || {
  total: execNum(ops.snapshot && ops.snapshot.bot_delivery_total),
  online_count: execNum(ops.snapshot && ops.snapshot.bot_online_stuck_total),
  offline_count: Math.max(0, execNum(ops.snapshot && ops.snapshot.bot_delivery_total) - execNum(ops.snapshot && ops.snapshot.bot_online_stuck_total)),
  buckets: emptyBuckets(),
 };
 const orphan = (hist && hist.orphan) || { total: execNum(ops.snapshot && ops.snapshot.orphan_total), buckets: emptyBuckets() };
 const totalUndeliv = hist ? execNum(hist.total_undelivered) : (execNum(human.total) + execNum(bot.total) + execNum(orphan.total));

 const wrap = execEl('div', 'v4c-hist-wrap');
 wrap.dataset.v4cChart = 'ops-age-histogram';
 wrap.dataset.v4cAsOf = asOfIso;
 wrap.append(
  execEl('div', 'v4c-hist-banner', execT(
   '미전달 ' + totalUndeliv + '건 경과시간(sent_at) · 클릭 → 큐 상세',
   totalUndeliv + ' undelivered age(sent_at) · click for queue detail',
  )),
 );

 const renderGroup = (cfg) => {
  const grp = execEl('div', 'v4c-hist-group');
  grp.dataset.v4cHistGroup = cfg.tab;
  const hd = execEl('div', 'v4c-hist-hd');
  hd.append(
   execEl('span', 'v4c-hist-title', cfg.title + ' (' + cfg.total + execT('건', '') + ')'),
   execEl('span', 'v4c-hist-meta' + (cfg.metaCls ? ' ' + cfg.metaCls : ''), cfg.meta),
  );
  grp.append(hd);

  const buckets = Array.isArray(cfg.buckets) && cfg.buckets.length ? cfg.buckets : emptyBuckets();
  const maxCnt = Math.max(1, ...buckets.map(b => execNum(b.count)));
  const rows = cfg.compactZero && cfg.total > 0
   ? buckets.filter(b => execNum(b.count) > 0)
   : (cfg.compactZero && cfg.total === 0 ? buckets.slice(-2) : buckets);

  for (const b of rows) {
   const cnt = execNum(b.count);
   const pct = cnt > 0 ? Math.max(4, Math.round((cnt / maxCnt) * 100)) : 0;
   const lbl = execV4cAgeBucketLabel(b.key);
   const rowBtn = execEl('button', 'v4c-hist-row');
   rowBtn.type = 'button';
   rowBtn.dataset.execKey = 'v4c-hist:' + cfg.tab + ':' + b.key;
   rowBtn.dataset.v4cQueueTab = cfg.tab;
   rowBtn.dataset.v4cAgeBucket = b.key;
   rowBtn.dataset.v4cBucketCount = String(cnt);
   rowBtn.disabled = cnt === 0;
   rowBtn.setAttribute('aria-label', execT(
    cfg.title + ' ' + lbl + ' 경과 ' + cnt + '건 · 클릭하여 큐 상세 열기',
    cfg.title + ' ' + lbl + ' age ' + cnt + ' · open queue detail',
   ));

   const track = execEl('span', 'v4c-hist-bar-bg');
   track.setAttribute('aria-hidden', 'true');
   const fill = execEl('i', 'v4c-hist-bar ' + cfg.barCls);
   fill.style.width = pct + '%';
   track.append(fill);

   rowBtn.append(
    execEl('span', 'v4c-hist-lbl', lbl),
    track,
    execEl('span', 'v4c-hist-cnt' + (cnt === maxCnt && cnt > 0 ? ' is-peak' : ''), String(cnt)),
   );
   rowBtn.addEventListener('click', ev => {
    if (cnt === 0) return;
    const qOpts = { ageBucket: b.key, ageAsOf: asOfIso, expectedBucketCount: cnt, autoFocusSingle: cnt === 1 };
    if (cfg.tab === 'human') execOpenHumanQueue(qOpts, ev.currentTarget);
    else if (cfg.tab === 'orphan') execOpenBotQueue({ ...qOpts, focusOrphans: true }, ev.currentTarget);
    else execOpenBotQueue(qOpts, ev.currentTarget);
   });
   grp.append(rowBtn);
  }
  return grp;
 };

 const botActCnt = execNum(bot.actionable_pending_count != null ? bot.actionable_pending_count : (ops.snapshot && ops.snapshot.bot_actionable_pending_total != null ? ops.snapshot.bot_actionable_pending_total : bot.online_count));
 const botOffCnt = execNum(bot.offline_waiting_count != null ? bot.offline_waiting_count : (ops.snapshot && ops.snapshot.bot_offline_waiting_total != null ? ops.snapshot.bot_offline_waiting_total : bot.offline_count));
 const botUnkCnt = execNum(bot.delivery_ack_unknown_count != null ? bot.delivery_ack_unknown_count : (ops.snapshot && ops.snapshot.bot_delivery_ack_unknown_total));
 const botResCnt = execNum(bot.resolved_or_informational_count != null ? bot.resolved_or_informational_count : (ops.snapshot && ops.snapshot.bot_resolved_or_informational_total));
 const botHistMetaParts = [
  execT('조치 ' + botActCnt, 'Act ' + botActCnt),
  execT('오프 ' + botOffCnt, 'Off ' + botOffCnt),
 ];
 if (botUnkCnt > 0) botHistMetaParts.push(execT('확인불명 ' + botUnkCnt, 'Unk ' + botUnkCnt));
 if (botResCnt > 0) botHistMetaParts.push(execT('종결·참고 ' + botResCnt, 'Res ' + botResCnt));

 wrap.append(
  renderGroup({
   tab: 'human',
   title: execT('사람 미확인', 'Human Unread'),
   total: execNum(human.total),
   meta: execT('사람 delivered=0', 'Human delivered=0'),
   barCls: 'is-human',
   buckets: human.buckets,
   compactZero: false,
  }),
  renderGroup({
   tab: 'bot',
   title: execT('봇 전달대기', 'Bot Delivery'),
   total: execNum(bot.total),
   meta: botHistMetaParts.join(' · '),
   metaCls: botActCnt > 0 ? 'is-teal' : '',
   barCls: 'is-bot',
   buckets: bot.buckets,
   compactZero: false,
  }),
  renderGroup({
   tab: 'orphan',
   title: execT('고아/종결', 'Orphan'),
   total: execNum(orphan.total),
   meta: execNum(orphan.total) > 0 ? execT('미등록 분리', 'Legacy') : execT('0건', '0'),
   metaCls: execNum(orphan.total) > 0 ? 'is-amber' : '',
   barCls: 'is-orphan',
   buckets: orphan.buckets,
   compactZero: true,
  }),
 );

 return wrap;
}

// --- Phase 2 Honest Gates: Activity Unit Strip, KST Heatmap (Detail), Matrix Heatmap Tone ---
function execV4cBuildActivityUnitStrip(act) {
 const a = act || {};
 const zeroDenom = execV4cHasZeroDenominator(a);
 const wallStr = execV4cFormatDuration(a.wall_clock_observed_hours, a.wall_clock_observed_ms);
 const obsBotStr = execV4cFormatDuration(a.observed_bot_hours, a.observed_bot_ms);
 const denomBotStr = execV4cFormatDuration(a.denominator_bot_hours, a.denominator_bot_ms);
 const covPct = execNum(a.coverage_pct);
 const botCnt = execNum(a.bot_count || (Array.isArray(a.by_bot) ? a.by_bot.length : 0));

 const box = execEl('div', 'v4c-act-unit-strip');
 box.dataset.v4cUnitSep = '1';
 if (zeroDenom) {
  box.append(execEl('span', 'v4c-act-unit-item', execT('관측 분모 없음 · 미측정 (' + botCnt + '봇)', 'No denominator · Unmeasured (' + botCnt + ' bots)')));
  return box;
 }
 box.append(
  execEl('span', 'v4c-act-unit-item', execT('벽시계 관측 ' + wallStr + ' (' + botCnt + '봇)', 'Wall-clock ' + wallStr + ' (' + botCnt + ' bots)')),
  execEl('span', 'v4c-act-unit-sep', '≠'),
  execEl('span', 'v4c-act-unit-item', execT('합산 ' + obsBotStr + ' / ' + denomBotStr + ' 봇·시간 (' + covPct + '%)', 'Sum ' + obsBotStr + ' / ' + denomBotStr + ' bot-hrs (' + covPct + '%)')),
 );
 return box;
}

function execV4cBuildActivityHeatmapCard(act) {
 const days = Array.isArray(act && act.kst_heatmap_days) ? act.kst_heatmap_days : [];
 if (!days.length) return null;

 const card = execEl('section', 'exec-dw-card v4c-hm-detail-card');
 card.dataset.v4cChart = 'activity-kst-heatmap';
 const head = execEl('div', 'exec-dw-card-head');
 head.append(
  execEl('h2', 'exec-dw-card-title', execT('날짜 × 시간대(KST) 활동 히트맵', 'KST Date × Time Activity Heatmap')),
  execEl('span', 'exec-tag', execT('빗금 = 미관측 (0/오프라인 대체 금지)', 'Hatched = Unmeasured (never 0/offline)')),
 );
 card.append(head, execV4cBuildActivityUnitStrip(act));

 const grid = execEl('div', 'v4c-hm-grid');
 for (const d of days) {
  grid.append(execEl('span', 'v4c-hm-day-lbl', execStr(d.label || d.day_kst)));
  for (const sl of (Array.isArray(d.slots) ? d.slots : [])) {
   const st = execStr(sl.state || 'unmeasured');
   const cell = execEl('span', 'v4c-hm-cell is-' + st);
   cell.dataset.v4cHeatmapState = st;
   const hrTxt = String(sl.hour_start).padStart(2, '0') + ':00';
   cell.title = execStr(d.label) + ' ' + hrTxt + ' KST · ' + (st === 'unmeasured' ? execT('미관측', 'Unmeasured') : st);
   grid.append(cell);
  }
 }
 card.append(grid);

 const axis = execEl('div', 'v4c-hm-time-axis');
 for (const t of ['00시', '06시', '12시', '18시', '24시']) {
  axis.append(execEl('span', '', execT(t, t.replace('시', 'h'))));
 }
 card.append(axis);
 return card;
}

function execV4cMatrixHeatmapTone(count, maxCount) {
 const c = execNum(count);
 if (c <= 0 || maxCount <= 0) return 'is-none';
 const ratio = c / maxCount;
 if (ratio <= 0.25) return 'v4c-hm-t1';
 if (ratio <= 0.50) return 'v4c-hm-t2';
 if (ratio <= 0.75) return 'v4c-hm-t3';
 return 'v4c-hm-t4';
}

if (typeof window !== 'undefined') {
 window.execV4cBuildUnifiedRow1 = execV4cBuildUnifiedRow1;
 window.execV4cBuildUtilizationCard = execV4cBuildUtilizationCard;
 window.execV4cFormatDuration = execV4cFormatDuration;
 window.execV4cBuildOrgStackedTable = execV4cBuildOrgStackedTable;
 window.execV4cBuildBusinessBullets = execV4cBuildBusinessBullets;
 window.execV4cBuildOpsAgeHistogram = execV4cBuildOpsAgeHistogram;
 window.execV4cBuildActivityUnitStrip = execV4cBuildActivityUnitStrip;
 window.execV4cBuildActivityHeatmapCard = execV4cBuildActivityHeatmapCard;
 window.execV4cMatrixHeatmapTone = execV4cMatrixHeatmapTone;
 window.execV4cAgeBucketLabel = execV4cAgeBucketLabel;
}
