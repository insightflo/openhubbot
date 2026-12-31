// --- Executive Dashboard v4c Phase 1 Semantic Charts & Phase 2 Honest Gates ---
// Dedicated renderer module keeping 07c-exec-dashboard-v4.js & 07e-exec-detail-workspace.js
// well under 1,500 lines. Uses safe DOM & SVG createElementNS only with full keyboard
// accessibility and single brand accent (--teal).
//
// Phase 1 Charts:
//   1. Chart ①: Period Task Completion Trend (Thin SVG Line Chart, KST rolling buckets)
//   2. Chart ②: Current Open Task Composition (Single SVG Donut, mutually exclusive)
//   3. Chart ③: 01 Org Execution (Absolute-Scaled Horizontal Stacked Bars + sum row)
//   4. Chart ④: 02 Business Result vs Target (Bullet Chart with ↑/↓ + >=3 readings gate)
//   5. Chart ⑤: 03 Ops Queue Age Distribution (5-Bucket Horizontal Age Histogram)
// Phase 2 Honest Gates:
//   - 04 Activity: wall-clock span vs summed bot-hours + KST detail heatmap (hatched unmeasured)
//   - 05 Matrix: single --teal 4-step heatmap ONLY when >= 1 dual-linked cell exists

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

// --- Chart ①: Period Task Completion Trend (Thin SVG Line Chart) ---
function execV4cBuildCompletionLineCard(data) {
 const tasks = (data && data.kpis && data.kpis.tasks) || {};
 const series = tasks.completion_series || {};
 const buckets = Array.isArray(series.buckets) ? series.buckets : [];
 const totalDone = execNum(tasks.done_in_window != null ? tasks.done_in_window : series.total_in_window);
 const winKey = execStr(data && data.window) || execV4State.window || '7d';
 const winPrefix = winKey === '24h'
  ? execT('최근 24시간', 'Rolling 24h')
  : winKey === '30d'
   ? execT('최근 30일', 'Rolling 30d')
   : execT('롤링 7일', 'Rolling 7d');

 const card = execEl('article', 'exec-panel v4c-card');
 card.id = 'execV4cCompletionChart';
 card.dataset.v4cChart = 'completion-line';
 card.setAttribute('aria-labelledby', 'execV4cCompletionTitle');

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title v4c-card-title');
 title.id = 'execV4cCompletionTitle';
 title.append(
  execEl('span', 'exec-kicker', '①'),
  document.createTextNode(execT(winPrefix + ' 업무 완료 변화', winPrefix + ' Task Completions')),
 );
 const covPct = series.completed_at_coverage_pct != null ? Math.round(Number(series.completed_at_coverage_pct)) : 100;
 const fallbackCnt = execNum(series.fallback_updated_at_count);
 const tagTxt = fallbackCnt > 0
  ? execT('Line · completed_at ' + covPct + '% (보조 ' + fallbackCnt + ')', 'Line · completed_at ' + covPct + '% (+' + fallbackCnt + ' fallback)')
  : execT('Line · completed_at ' + covPct + '%', 'Line · completed_at ' + covPct + '%');
 head.append(title, execEl('span', 'exec-tag is-teal', tagTxt));

 const body = execEl('div', 'v4c-line-split');

 // Left numeric readout + honest partial/zero explanation
 const left = execEl('div', 'v4c-line-summary');
 const totalBtn = execEl('button', 'v4c-big-val-btn');
 totalBtn.type = 'button';
 totalBtn.dataset.execKey = 'v4c-done-total';
 totalBtn.setAttribute('aria-label', execT(winPrefix + ' 완료 업무 ' + totalDone + '건 전체 목록 보기', 'View all ' + totalDone + ' completed tasks'));
 totalBtn.append(execEl('strong', 'v4c-big-val', totalDone + execT('건', '')));
 totalBtn.addEventListener('click', ev => execDrill('kpi_tasks', {
  title: execT(winPrefix + ' 완료 업무 목록', winPrefix + ' Completed Tasks'),
  initialTaskFilter: 'done_window',
 }, ev.currentTarget));
 left.append(totalBtn);

 const lastB = buckets.length ? buckets[buckets.length - 1] : null;
 const firstB = buckets.length ? buckets[0] : null;
 const partialLabels = [];
 if (firstB && firstB.is_partial) partialLabels.push(execStr(firstB.label));
 if (lastB && lastB !== firstB && lastB.is_partial) partialLabels.push(execStr(lastB.label));
 const sub1 = execEl('div', 'v4c-line-sub', execT('점 클릭 → 해당 KST 버킷 목록', 'Click point for exact KST bucket'));
 const sub2Text = partialLabels.length
  ? execT(
     partialLabels.join('·') + ' 부분 구간' + (lastB && execNum(lastB.count) === 0 ? ' · 마지막 실측 0건' : ''),
     partialLabels.join('·') + ' partial' + (lastB && execNum(lastB.count) === 0 ? ' · latest measured 0' : ''),
    )
  : execT('KST 기준 실측 집계', 'Measured in KST');
 const sub2 = execEl('div', 'v4c-line-sub', sub2Text);
 const sub3 = execEl('div', 'v4c-line-note', execT('실측 0 ≠ 미측정 공백', 'Measured 0 ≠ missing gap'));
 left.append(sub1, sub2, sub3);
 body.append(left);

 // Right crisp SVG Thin Line Chart + accessible point buttons
 const plotWrap = execEl('div', 'v4c-line-plot');
 plotWrap.dataset.v4cLineBuckets = String(buckets.length);

 if (!buckets.length) {
  plotWrap.append(execEl('p', 'exec-empty-msg', execT('조회 기간의 버킷 데이터가 없습니다.', 'No bucket data for this window.')));
 } else {
  const W = 360;
  const H = 104;
  const padL = 32;
  const padR = 14;
  const padT = 16;
  const padB = 22;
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

  // Y gridlines + ticks (unit: 건)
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
    x: padL - 5, y: (gy + 3).toFixed(1),
    'text-anchor': 'end',
    class: 'v4c-axis-txt',
   }, lbl));
  }

  // Segments: solid for full-to-full interior, dashed when touching a partial start/end bucket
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

  // Smart X-label stride so 7d shows all, 24h/30d never overlap
  const n = pts.length;
  const xStride = n <= 9 ? 1 : n <= 16 ? 2 : n <= 26 ? 4 : 5;
  const showValLabels = n <= 10;

  for (const p of pts) {
   const isPeak = rawMax > 0 && p.count === rawMax;
   const isPartial = Boolean(p.b.is_partial);
   const r = isPeak ? 3.8 : 3.2;
   svg.append(execV4cSvg('circle', {
    cx: p.x.toFixed(1),
    cy: p.y.toFixed(1),
    r: String(r),
    class: isPartial ? 'v4c-line-dot is-partial' : 'v4c-line-dot',
   }));

   if (showValLabels || isPeak || p.idx === n - 1) {
    svg.append(execV4cSvg('text', {
     x: p.x.toFixed(1),
     y: Math.max(9, p.y - 6).toFixed(1),
     'text-anchor': 'middle',
     class: (isPeak || p.idx === n - 1) ? 'v4c-val-txt is-em' : 'v4c-val-txt',
    }, String(p.count)));
   }

   const showX = (p.idx === 0) || (p.idx === n - 1) || (p.idx % xStride === 0 && (n - 1 - p.idx) >= Math.ceil(xStride * 0.6));
   if (showX) {
    svg.append(execV4cSvg('text', {
     x: p.x.toFixed(1),
     y: String(H - 6),
     'text-anchor': 'middle',
     class: p.idx === n - 1 ? 'v4c-axis-txt is-today' : 'v4c-axis-txt',
    }, execStr(p.b.label)));
   }
  }

  plotWrap.append(svg);

  // Interactive keyboard-accessible button targets positioned over every data point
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
   const lblDesc = execStr(b.short_label || b.label || b.key);
   btn.setAttribute('aria-label', execT(
    lblDesc + ' KST 완료 ' + p.count + '건' + (b.is_partial ? ' (부분 구간)' : '') + ' · 실측 · 클릭하여 목록 열기',
    lblDesc + ' KST completed ' + p.count + (b.is_partial ? ' (partial)' : '') + ' · measured · open tasks',
   ));
   btn.title = lblDesc + ' KST: ' + p.count + execT('건', '');
   btn.addEventListener('click', ev => {
    execDrill('kpi_tasks', {
     title: execT('업무 완료 (' + lblDesc + ' KST)', 'Completed Tasks (' + lblDesc + ' KST)'),
     initialTaskFilter: 'done_window',
     bucketStart: execStr(b.range_start_iso),
     bucketEnd: execStr(b.range_end_iso),
     bucketLabel: lblDesc,
     dateKst: series.granularity === 'day_kst' ? execStr(b.date_kst || b.key) : '',
     bucketTaskIds: Array.isArray(b.task_ids) ? b.task_ids : [],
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

// --- Chart ②: Current Open Task Composition (SINGLE SVG Donut on entire dashboard!) ---
function execV4cBuildOpenDonutCard(data) {
 const tasks = (data && data.kpis && data.kpis.tasks) || {};
 const inProg = execNum(tasks.in_progress);
 const queued = execNum(tasks.queued);
 const review = execNum(tasks.review);
 const openTotal = inProg + queued + review;
 const overdue = execNum(tasks.overdue);

 const card = execEl('article', 'exec-panel v4c-card');
 card.id = 'execV4cOpenDonutChart';
 card.dataset.v4cChart = 'open-donut';
 card.setAttribute('aria-labelledby', 'execV4cDonutTitle');

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title v4c-card-title');
 title.id = 'execV4cDonutTitle';
 title.append(
  execEl('span', 'exec-kicker', '②'),
  document.createTextNode(execT('현재 열린 업무 구성비 (단일 도넛)', 'Open Task Mix (Single Donut)')),
 );
 head.append(title, execEl('span', 'exec-tag is-teal', execT('Donut · 배타 합계 ' + openTotal, 'Donut · Total ' + openTotal)));

 const body = execEl('div', 'v4c-donut-body');

 // Single flat SVG donut (ONLY donut on the entire dashboard)
 const r = 32;
 const cx = 44;
 const cy = 44;
 const circ = 2 * Math.PI * r;
 const slices = [
  { key: 'in_progress', label: execT('진행 중', 'In progress'), count: inProg, cls: 'is-prog' },
  { key: 'queued', label: execT('대기', 'Queued'), count: queued, cls: 'is-queued' },
  { key: 'review', label: execT('검토 대기', 'Review'), count: review, cls: 'is-review' },
 ];

 const svgWrap = execEl('div', 'v4c-donut-svg-wrap');
 const svg = execV4cSvg('svg', {
  class: 'v4c-donut-svg',
  width: '88',
  height: '88',
  viewBox: '0 0 88 88',
  role: 'img',
  'aria-label': execT(
   '현재 열린 업무 ' + openTotal + '건 구성: 진행 중 ' + inProg + '건, 대기 ' + queued + '건, 검토 대기 ' + review + '건',
   openTotal + ' open tasks: ' + inProg + ' in progress, ' + queued + ' queued, ' + review + ' review',
  ),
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
   arc.addEventListener('click', () => {
    execDrill('kpi_tasks', {
     title: execT('열린 업무 · ' + s.label, 'Open Tasks · ' + s.label),
     initialTaskFilter: s.key,
    }, svgWrap);
   });
   ringGroup.append(arc);
   accLen += segLen;
  }
 }
 svg.append(ringGroup);
 svg.append(execV4cSvg('text', { x: String(cx), y: '42', 'text-anchor': 'middle', class: 'v4c-donut-total' }, String(openTotal)));
 svg.append(execV4cSvg('text', { x: String(cx), y: '54', 'text-anchor': 'middle', class: 'v4c-donut-sub' }, execT('열린 업무', 'Open')));
 svgWrap.append(svg);

 // Adjacent interactive legend + strictly separate overlapping Overdue pill
 const legend = execEl('div', 'v4c-donut-legend');
 for (const s of slices) {
  const pct = openTotal > 0 ? ((s.count / openTotal) * 100).toFixed(1) : '0.0';
  const rowBtn = execEl('button', 'v4c-donut-leg-btn');
  rowBtn.type = 'button';
  rowBtn.dataset.execKey = 'v4c-donut:' + s.key;
  rowBtn.dataset.v4cDonutSlice = s.key;
  rowBtn.dataset.v4cCount = String(s.count);
  rowBtn.dataset.v4cPct = pct;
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
   execDrill('kpi_tasks', {
    title: execT('열린 업무 · ' + s.label, 'Open Tasks · ' + s.label),
    initialTaskFilter: s.key,
   }, ev.currentTarget);
  });
  legend.append(rowBtn);
 }

 // Overlapping overdue kept STRICTLY outside the 100% mutually exclusive donut!
 const sepRow = execEl('div', 'v4c-donut-sep');
 sepRow.dataset.v4cOverdueSeparate = '1';
 sepRow.append(execEl('span', 'v4c-donut-sep-lbl', execT('중첩 지연 (열린 업무 내)', 'Overlapping overdue')));
 const overBtn = execEl('button', 'exec-tag exec-tag-btn ' + (overdue > 0 ? 'is-red' : ''));
 overBtn.type = 'button';
 overBtn.dataset.execKey = 'v4c-donut:overdue';
 overBtn.dataset.v4cDonutOverdue = String(overdue);
 overBtn.textContent = overdue > 0
  ? execT('지연 ' + overdue + '건 별도', 'Overdue ' + overdue + ' sep')
  : execT('지연 0건', 'Overdue 0');
 overBtn.setAttribute('aria-label', execT('중첩 지연 업무 ' + overdue + '건 별도 목록 열기', 'Open ' + overdue + ' overdue tasks'));
 overBtn.addEventListener('click', ev => {
  execDrill('kpi_tasks', {
   title: execT('기한 초과 업무 (중첩 별도)', 'Overdue Tasks (Separate)'),
   initialTaskFilter: 'overdue',
  }, ev.currentTarget);
 });
 sepRow.append(overBtn);
 legend.append(sepRow);

 body.append(svgWrap, legend);
 card.append(head, body);
 return card;
}

function execV4cBuildChartsRow(data) {
 const row = execEl('section', 'v4c-charts-row');
 row.id = 'execV4cChartsRow';
 row.setAttribute('aria-label', execT('업무 완료 추이 및 열린 업무 구성', 'Task completion trend and open composition'));
 row.append(execV4cBuildCompletionLineCard(data), execV4cBuildOpenDonutCard(data));
 return row;
}

// --- Chart ③: 01 Org Absolute-Scaled Horizontal Stacked Bars ---
function execV4cBuildOrgStackedTable(data, expanded) {
 const orgs = Array.isArray(data.orgs) ? data.orgs : [];
 const winTag = data.window === '24h' ? '24h' : data.window === '30d' ? '30일' : '7일';
 const maxDisplayTotal = Math.max(1, ...orgs.map(execV4cOrgDisplayTotal));

 const wrap = execEl('div', 'v4c-org-wrap');
 wrap.dataset.v4cChart = 'org-stacked-bars';

 // Legend clarifying absolute scaling & overlapping warning separation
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
 legend.append(execEl('span', 'v4c-lg-note', execT('최대 조직(' + maxDisplayTotal + ') 비례 · 지연/막힘 중첩 분리', 'Scaled to max org (' + maxDisplayTotal + ') · warnings separate')));
 wrap.append(legend);

 const scroll = execEl('div', 'exec-table-scroll');
 const table = execEl('table', 'exec-table v4c-org-table');
 const thead = document.createElement('thead');
 const hr = document.createElement('tr');
 for (const [lbl, w, align] of [
  [execT('조직', 'Org'), '24%', ''],
  [execT('봇', 'Bots'), '10%', 'center'],
  [execT('규모 비례 분포 + 건수', 'Volume-Scaled Mix & Counts'), '46%', ''],
  [execT('중첩 경고', 'Warnings'), '20%', 'right'],
 ]) {
  const th = execEl('th', '', lbl);
  th.style.width = w;
  if (align) th.style.textAlign = align;
  hr.append(th);
 }
 thead.append(hr);

 const tbody = document.createElement('tbody');
 const rowsToShow = expanded ? orgs : orgs.slice(0, 7);
 for (const org of rowsToShow) {
  const tr = document.createElement('tr');
  const orgKey = org.id == null ? 'unassigned' : String(org.id);
  const done = execNum(org.window_done);
  const inProg = execNum(org.in_progress);
  const rev = execNum(org.review);
  const queued = execV4cOrgQueuedCount(org);
  const displayTotal = execV4cOrgDisplayTotal(org);
  const scalePct = maxDisplayTotal > 0 ? Math.min(100, (displayTotal / maxDisplayTotal) * 100) : 0;

  // Col 1: Org name
  const tdName = document.createElement('td');
  const nameBtn = execCellBtn('exec-row-btn', org.name + ' ' + execT('조직 상세 보기', 'open org details'), 'org-row:' + orgKey, 'org-name', trig => execDrill('org_detail', { org }, trig));
  nameBtn.append(execEl('span', 'exec-cell-title', org.name), execEl('span', 'exec-cell-sub', org.lead_summary || execT('담당 리드 미지정', 'No lead')));
  tdName.append(nameBtn);

  // Col 2: Bot count
  const tdBots = document.createElement('td');
  tdBots.style.textAlign = 'center';
  const botBtn = execCellBtn('exec-cell-btn exec-cell-btn--num exec-num', org.name + ' ' + execT('소속 봇 ' + execNum(org.bot_count) + '개 보기', 'open ' + execNum(org.bot_count) + ' bots'), 'org-bots:' + orgKey, 'org-bots', trig => execDrill('org_detail', { org, focusSection: 'bots' }, trig));
  botBtn.textContent = String(execNum(org.bot_count));
  tdBots.append(botBtn);

  // Col 3: Absolute-scaled stacked bar + exact clickable counts
  const tdBar = document.createElement('td');
  const barBox = execEl('div', 'v4c-org-bar-box');
  const track = execEl('div', 'v4c-stack-outer');
  track.dataset.v4cOrgBar = orgKey;
  track.dataset.v4cDisplayTotal = String(displayTotal);
  track.dataset.v4cScalePct = scalePct.toFixed(1);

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
    segBtn.addEventListener('click', ev => execDrill('org_detail', { org, initialTaskFilter: segFilter, focusSection: 'tasks' }, ev.currentTarget));
    inner.append(segBtn);
   }
   track.append(inner);
  }
  // Empty 0-task org leaves the 10px proportional track cleanly empty (exact `총 0` shown right below).

  // Clickable count breakdown preserving PR #495 data-exec-cell contracts
  const countsRow = execEl('div', 'v4c-org-counts');
  countsRow.append(execEl('strong', 'v4c-org-tot', execT('총 ' + displayTotal, 'Tot ' + displayTotal)));

  const doneFilter = done > 0 ? 'done_window' : 'all';
  const doneBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT(winTag + ' 완료 ' + done + '건 보기', winTag + ' done ' + done), 'org-done:' + orgKey, 'org-done', trig => execDrill('org_detail', { org, initialTaskFilter: doneFilter, focusSection: 'tasks' }, trig));
  doneBtn.dataset.execFilter = doneFilter;
  doneBtn.textContent = execT('완 ' + done, 'D ' + done);

  const progBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT('진행 중 업무 ' + inProg + '건 보기', 'in-progress tasks (' + inProg + ')'), 'org-inprog:' + orgKey, 'org-in-progress', trig => execDrill('org_detail', { org, initialTaskFilter: 'in_progress', focusSection: 'tasks' }, trig));
  progBtn.textContent = execT('진 ' + inProg, 'A ' + inProg);

  const revBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT('검토 대기 업무 ' + rev + '건 보기', 'review tasks (' + rev + ')'), 'org-review:' + orgKey, 'org-review', trig => execDrill('org_detail', { org, initialTaskFilter: 'review', focusSection: 'tasks' }, trig));
  revBtn.textContent = execT('검 ' + rev, 'R ' + rev);

  const qBtn = execCellBtn('v4c-cnt-btn', org.name + ' ' + execT('대기 업무 ' + queued + '건 보기', 'queued tasks (' + queued + ')'), 'org-queued:' + orgKey, 'org-queued', trig => execDrill('org_detail', { org, initialTaskFilter: 'queued', focusSection: 'tasks' }, trig));
  qBtn.textContent = execT('대 ' + queued, 'Q ' + queued);

  countsRow.append(doneBtn, progBtn, revBtn, qBtn);
  barBox.append(track, countsRow);
  tdBar.append(barBox);

  // Col 4: Separate overlapping warning pill
  const tdSt = document.createElement('td');
  tdSt.style.textAlign = 'right';
  const stInfo = execOrgStatusTag(org);
  const stFilter = org.status_badge === 'delayed' ? 'overdue' : org.status_badge === 'waiting' ? 'review' : (org.status_badge === 'blocked' && execNum(org.overdue) > 0 ? 'overdue' : 'all');
  const stBtn = execCellBtn('exec-tag exec-tag-btn' + (stInfo.cls ? ' ' + stInfo.cls : ''), org.name + ' ' + execT('상태 ' + stInfo.text + ' 원인 및 조치 보기', 'status ' + stInfo.text + ' cause & action'), 'org-status:' + orgKey, 'org-status', trig => execDrill('org_detail', { org, initialTaskFilter: stFilter, focusSection: 'status' }, trig));
  stBtn.textContent = stInfo.text;
  tdSt.append(stBtn);

  tr.append(tdName, tdBots, tdBar, tdSt);
  tbody.append(tr);
 }

 // Explicit honest summary footer row: 기간 완료 + 현재 열린 (표시 합계)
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

// --- Chart ④: 02 Business Result vs Target (Bullet Chart + ↑/↓ + >=3 readings gate) ---
function execV4cBuildMiniSparkline(readings) {
 const W = 54;
 const H = 18;
 const pad = 2.5;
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
  r: '2.2',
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
  execEl('span', 'v4c-lg-item', execT('↓ 감소 목표(좌측 양호)', '↓ Lower better')),
  execEl('span', 'v4c-lg-note', execT('이력 3회+ 추이선', 'Line gate >=3')),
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

  // Row header: business name + measure + native window + direction + status badge
  const topRow = execEl('div', 'v4c-biz-top');
  const nameBtn = execCellBtn('exec-row-btn v4c-biz-name-btn', biz.name + ' ' + execT('사업 상세 보기', 'open business details'), 'biz-row:' + biz.id, 'biz-name', trig => execDrill('business_detail', { business: biz }, trig));
  const titleLine = execEl('span', 'v4c-biz-title-line');
  titleLine.append(execEl('span', 'exec-cell-title', biz.name));
  if (nativeWinLabel) titleLine.append(execEl('span', 'v4c-win-badge', nativeWinLabel));
  const dirBadge = execEl('span', 'v4c-dir-badge' + (better === 'down' ? ' is-down' : ''), dirArrow);
  dirBadge.dataset.v4cBetter = better;
  dirBadge.setAttribute('aria-label', better === 'down' ? execT('낮을수록 양호', 'Lower is better') : execT('높을수록 양호', 'Higher is better'));
  titleLine.append(dirBadge);
  nameBtn.append(titleLine, execEl('span', 'exec-cell-sub', biz.measure_name || biz.goal || execT('목표 미입력', 'No goal')));

  const stInfo = execBizStatusTag(biz);
  const stBtn = execCellBtn('exec-tag exec-tag-btn' + (stInfo.cls ? ' ' + stInfo.cls : ''), biz.name + ' ' + execT('상태 ' + stInfo.text + ' 원인 및 조치 보기', 'status ' + stInfo.text + ' reason & action'), 'biz-status:' + biz.id, 'biz-status', trig => execDrill('business_detail', { business: biz, focusSection: 'status' }, trig));
  stBtn.textContent = stInfo.text;
  topRow.append(nameBtn, stBtn);

  // Middle Bullet Chart button (clicks -> #detail/business/:id?section=measures)
  const curStr = hasVal ? execFormatNumber(curVal, unitLabel) : execT('미측정', 'Unmeasured');
  const tgtStr = targetConfirmed
   ? ((better === 'down' ? '≤ ' : execT('목표 ', 'Target ')) + execFormatNumber(tgtVal, unitLabel) + ' ' + dirArrow)
   : execT('목표 미확정', 'Target unconfirmed');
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
   const unconf = execEl('span', 'v4c-bullet-unconfirmed', execT('확정 목표 없음 · 목표선 생략', 'No confirmed target · line omitted'));
   unconf.dataset.v4cTargetOmitted = '1';
   trackWrap.append(unconf);
  }

  // Phase 2 conditional mini-line gate: ONLY render sparkline when reading_count >= 3!
  const trendBox = execEl('div', 'v4c-bullet-trend');
  const spark = readingCount >= 3 ? execV4cBuildMiniSparkline(recentReadings) : null;
  if (spark) {
   trendBox.append(spark);
  } else {
   const gateLbl = execEl('span', 'v4c-reading-gate', execT('이력 ' + readingCount + '회', readingCount + ' reads'));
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

  // Bottom compact meta row preserving biz-steps and biz-due cell buttons
  const metaRow = execEl('div', 'v4c-biz-meta-row');
  const steps = biz.task_steps || {};
  const stepsLinked = Boolean(steps.linked && execNum(steps.total) > 0);
  const stepsBtn = execCellBtn(
   'v4c-cnt-btn',
   biz.name + ' ' + (stepsLinked ? execT('연결 작업 단계 ' + execNum(steps.done) + '/' + execNum(steps.total) + ' 보기', 'linked steps') : execT('작업 단계 미연결 · 연결 보기', 'unlinked steps')),
   'biz-steps:' + biz.id,
   'biz-steps',
   trig => execDrill('business_detail', { business: biz, focusSection: 'steps' }, trig),
  );
  stepsBtn.textContent = stepsLinked
   ? execT('작업 ' + execNum(steps.done) + '/' + execNum(steps.total), 'Steps ' + execNum(steps.done) + '/' + execNum(steps.total))
   : execT('작업 미연결', 'Unlinked');

  const dueTxt = execShortDateKst(biz.target_by || biz.review_at) || '-';
  const dueBtn = execCellBtn(
   'v4c-cnt-btn',
   biz.name + ' ' + execT('기한 및 평가 일정 ' + dueTxt + ' 보기', 'due ' + dueTxt),
   'biz-due:' + biz.id,
   'biz-due',
   trig => execDrill('business_detail', { business: biz, focusSection: 'schedule' }, trig),
  );
  dueBtn.textContent = execT('기한 ' + dueTxt, 'Due ' + dueTxt);

  const readStr = biz.read_at ? (execT('측정 ', 'Read ') + execShortDateKst(biz.read_at)) : execT('측정 없음', 'No reading');
  metaRow.append(stepsBtn, dueBtn, execEl('span', 'v4c-biz-read-at', readStr));

  item.append(topRow, resBtn, metaRow);
  list.append(item);
 }

 wrap.append(list);
 return wrap;
}

// --- Chart ⑤: 03 Ops 5-Bucket Queue Age Histogram ---
function execV4cBuildOpsAgeHistogram(data) {
 const ops = (data && data.operations) || {};
 const hist = ops.queue_age_histogram || null;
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
 wrap.append(
  execEl('div', 'v4c-hist-banner', execT(
   '현재 미전달 ' + totalUndeliv + '건 실제 age(sent_at) 스냅샷 · 막대 클릭 → 큐 상세',
   totalUndeliv + ' undelivered live age(sent_at) · click bar for queue detail',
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
   : buckets;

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
    if (cfg.tab === 'human') execOpenHumanQueue({ ageBucket: b.key }, ev.currentTarget);
    else if (cfg.tab === 'orphan') execOpenBotQueue({ focusOrphans: true, ageBucket: b.key }, ev.currentTarget);
    else execOpenBotQueue({ ageBucket: b.key }, ev.currentTarget);
   });
   grp.append(rowBtn);
  }
  return grp;
 };

 wrap.append(
  renderGroup({
   tab: 'human',
   title: execT('사람 미확인', 'Human Unread'),
   total: execNum(human.total),
   meta: execT('사람 대상 delivered=0', 'Human delivered=0'),
   barCls: 'is-human',
   buckets: human.buckets,
   compactZero: false,
  }),
  renderGroup({
   tab: 'bot',
   title: execT('봇 전달대기', 'Bot Delivery'),
   total: execNum(bot.total),
   meta: execT('온라인 ' + execNum(bot.online_count) + ' · 오프라인 ' + execNum(bot.offline_count), 'Online ' + execNum(bot.online_count) + ' · Offline ' + execNum(bot.offline_count)),
   metaCls: 'is-teal',
   barCls: 'is-bot',
   buckets: bot.buckets,
   compactZero: false,
  }),
  renderGroup({
   tab: 'orphan',
   title: execT('고아/종결 릴레이', 'Orphan / Legacy'),
   total: execNum(orphan.total),
   meta: execNum(orphan.total) > 0 ? execT('미등록 대상 분리', 'Unregistered target') : execT('0건 정상', '0 clean'),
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
 const wallH = execNum(a.wall_clock_observed_hours);
 const obsBotH = execNum(a.observed_bot_hours);
 const denomBotH = execNum(a.denominator_bot_hours);
 const covPct = execNum(a.coverage_pct);
 const botCnt = execNum(a.bot_count || (Array.isArray(a.by_bot) ? a.by_bot.length : 0));

 const box = execEl('div', 'v4c-act-unit-strip');
 box.dataset.v4cUnitSep = '1';
 box.append(
  execEl('span', 'v4c-act-unit-item', execT('벽시계 관측 ' + wallH + 'h (' + botCnt + '봇)', 'Wall-clock ' + wallH + 'h (' + botCnt + ' bots)')),
  execEl('span', 'v4c-act-unit-sep', '≠'),
  execEl('span', 'v4c-act-unit-item', execT('합산 ' + obsBotH + ' / ' + denomBotH + ' 봇·시간 (' + covPct + '%)', 'Sum ' + obsBotH + ' / ' + denomBotH + ' bot-hrs (' + covPct + '%)')),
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
 window.execV4cBuildChartsRow = execV4cBuildChartsRow;
 window.execV4cBuildOrgStackedTable = execV4cBuildOrgStackedTable;
 window.execV4cBuildBusinessBullets = execV4cBuildBusinessBullets;
 window.execV4cBuildOpsAgeHistogram = execV4cBuildOpsAgeHistogram;
 window.execV4cBuildActivityUnitStrip = execV4cBuildActivityUnitStrip;
 window.execV4cBuildActivityHeatmapCard = execV4cBuildActivityHeatmapCard;
 window.execV4cMatrixHeatmapTone = execV4cMatrixHeatmapTone;
 window.execV4cAgeBucketLabel = execV4cAgeBucketLabel;
}
