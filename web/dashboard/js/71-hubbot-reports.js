// --- HubBot Reports (T3 web): reports drawer, document viewer, inline chat cards ---
// All report list/viewer logic lives here (UI gate: keep files under 2,500 lines).
// DOM is built exclusively with createElement/textContent (no markup injection APIs)
// and the palette stays on the existing --teal brand accent plus semantic status tokens.
const HUBBOT_REPORT_CATEGORIES = Object.freeze([
 { id: 'briefing', ko: '브리핑', en: 'Briefing', tone: 'neutral' },
 { id: 'analysis', ko: '분석', en: 'Analysis', tone: 'review' },
 { id: 'incident', ko: '장애', en: 'Incident', tone: 'danger' },
 { id: 'progress', ko: '진행', en: 'Progress', tone: 'info' },
 { id: 'decision', ko: '결정', en: 'Decision', tone: 'success' },
]);
const HUBBOT_REPORT_CATEGORY_FALLBACK = Object.freeze({ id: 'general', ko: '일반', en: 'General', tone: 'neutral' });
const HUBBOT_REPORT_MARKER_RE = /\[\[report:(\d{1,10})\|([^\[\]\n]{0,240})\]\]/;
const HUBBOT_REPORT_MARKER_SPLIT_RE = /\[\[report:(\d{1,10})\|([^\[\]\n]{0,240})\]\]/g;
const HUBBOT_REPORTS_LIMIT = 50;
let hubBotReportsState = {
 open: false, loading: false, inFlight: null, unsupported: false,
 rows: [], query: '', category: 'all', archived: false, error: '',
 viewerId: 0, viewerReport: null, viewerLoading: false, viewerError: '', viewerBusy: false, viewerMode: '',
 listDirty: false, listDeferred: false, renderSig: '',
 returnFocus: null, viewerReturnFocus: null, searchTimer: null, refreshTimer: null,
};
function hbrCategoryFor(raw) {
 const key = text(raw).trim().toLowerCase();
 const found = HUBBOT_REPORT_CATEGORIES.find(cat => cat.id === key);
 return found || HUBBOT_REPORT_CATEGORY_FALLBACK;
}
function hbrCategoryLabel(cat) {
 return t(cat.ko, cat.en);
}
function hbrFullStamp(value) {
 const ms = Date.parse(value);
 if (!Number.isFinite(ms)) return '';
 return new Date(ms).toLocaleString(lang === 'en' ? 'en-US' : 'ko-KR', { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
function hbrBodyLenLabel(report) {
 const len = num(report && report.body_len) || text(report && report.body_md).length;
 if (!len) return t('본문 없음', 'no body');
 if (len >= 1000) return ((len / 1000).toFixed(1) + 'k') + t('자', ' chars');
 return len.toLocaleString() + t('자', ' chars');
}
function hbrSectionsCount(report) {
 if (report && Number.isFinite(Number(report.sections_count)) && Number(report.sections_count) > 0) return Number(report.sections_count);
 if (report && Array.isArray(report.sections) && report.sections.length) return report.sections.length;
 return 0;
}
function hbrBuildBadge(cat, extraClass) {
 const badge = el('span', 'hbr-badge' + (cat.tone ? ' is-' + cat.tone : '') + (extraClass ? ' ' + extraClass : ''));
 badge.textContent = hbrCategoryLabel(cat);
 return badge;
}
// --- Toolbar entry button (HubBot room header) ---
function hbrSyncToolbarButtonVisibility() {
 const btn = $('ktmHubBotReportsBtn');
 const settingsBtn = $('ktmHubBotSettingsBtn');
 if (!btn) return;
 // The HubBot settings gear is shown exactly while the HubBot room is active,
 // so its `hidden` state doubles as the visibility signal for the reports entry.
 btn.hidden = !settingsBtn || settingsBtn.hidden;
}
function hbrEnsureToolbarButton() {
 const headActs = document.querySelector('.ktm-head .ktm-head-acts');
 if (!headActs) return;
 let btn = $('ktmHubBotReportsBtn');
 if (!btn) {
  btn = el('button', 'ktm-icon-tab ktm-hubbot-reports-btn');
  btn.type = 'button';
  btn.id = 'ktmHubBotReportsBtn';
  btn.hidden = true;
  const icoSlot = el('span', 'kub-ico-slot');
  icoSlot.setAttribute('aria-hidden', 'true');
  icoSlot.append(createKubaiIcon('doc', { size: 'sm' }));
  btn.append(icoSlot, el('span', 'ktm-btn-lbl kub-lbl'));
  btn.addEventListener('click', () => {
   if (hubBotReportsState.open) closeHubBotReportsDrawer(true);
   else openHubBotReportsDrawer();
  });
  const anchor = $('ktmVoiceReviewBtn');
  if (anchor && anchor.parentNode === headActs) headActs.insertBefore(btn, anchor);
  else headActs.append(btn);
 }
 setKubBtnLabel(btn, t('보고서', 'Reports'));
 const label = t('허브봇 보고서 목록 열기', 'Open HubBot reports list');
 btn.setAttribute('aria-label', label);
 btn.title = label;
 btn.setAttribute('aria-expanded', String(hubBotReportsState.open));
 btn.setAttribute('aria-controls', 'hubbotReportsDrawer');
 const settingsBtn = $('ktmHubBotSettingsBtn');
 if (settingsBtn && !settingsBtn.dataset.hbrWatched) {
  settingsBtn.dataset.hbrWatched = '1';
  const observer = new MutationObserver(() => hbrSyncToolbarButtonVisibility());
  observer.observe(settingsBtn, { attributes: true, attributeFilter: ['hidden'] });
 }
 hbrSyncToolbarButtonVisibility();
}
// --- Reports drawer (list modal) ---
function hbrDrawerHost() {
 // Reports live in the HubBot room, so the drawer mounts inside the messenger
 // dialog (same pattern as the gallery/thread drawers) to stay interactive
 // while the dialog is modal. Falls back to body for non-messenger hosts.
 const main = document.querySelector('#messengerDialog .ktm-main');
 if (main) return main;
 const dlg = $('messengerDialog');
 return dlg || document.body;
}
function hbrEnsureDrawer() {
 let drawer = $('hubbotReportsDrawer');
 if (drawer) return drawer;
 drawer = el('aside', 'hbr-drawer');
 drawer.id = 'hubbotReportsDrawer';
 drawer.setAttribute('role', 'dialog');
 drawer.setAttribute('aria-modal', 'false');
 drawer.setAttribute('aria-labelledby', 'hubbotReportsTitle');
 drawer.hidden = true;
 const head = el('header', 'hbr-drawer-head');
 const headMain = el('div', 'hbr-drawer-head-main');
 const title = el('h2', 'hbr-drawer-title');
 title.id = 'hubbotReportsTitle';
 const sub = el('p', 'hbr-drawer-sub');
 sub.id = 'hubbotReportsSub';
 headMain.append(title, sub);
 const closeBtn = el('button', 'hbr-drawer-close');
 closeBtn.type = 'button';
 closeBtn.textContent = '×';
 closeBtn.id = 'hubbotReportsClose';
 closeBtn.setAttribute('aria-label', t('보고서 목록 닫기', 'Close reports list'));
 head.append(headMain, closeBtn);
 const tools = el('div', 'hbr-drawer-tools');
 const searchWrap = el('div', 'hbr-drawer-search');
 const searchInput = document.createElement('input');
 searchInput.type = 'search';
 searchInput.id = 'hubbotReportsSearch';
 searchInput.autocomplete = 'off';
 searchWrap.append(searchInput);
 const chips = el('div', 'hbr-drawer-chips');
 chips.id = 'hubbotReportsChips';
 chips.setAttribute('role', 'group');
 const toolsRow = el('div', 'hbr-drawer-tools-row');
 const archiveBtn = el('button', 'hbr-chip hbr-archive-toggle');
 archiveBtn.type = 'button';
 archiveBtn.id = 'hubbotReportsArchiveToggle';
 const refreshBtn = el('button', 'hbr-tool-btn');
 refreshBtn.type = 'button';
 refreshBtn.id = 'hubbotReportsRefresh';
 const refreshIco = el('span', 'kub-ico-slot');
 refreshIco.setAttribute('aria-hidden', 'true');
 refreshIco.append(createKubaiIcon('refresh', { size: 'sm' }));
 refreshBtn.append(refreshIco, el('span', 'kub-lbl'));
 toolsRow.append(archiveBtn, refreshBtn);
 tools.append(searchWrap, chips, toolsRow);
 const status = el('div', 'hbr-drawer-status');
 status.id = 'hubbotReportsStatus';
 status.setAttribute('role', 'status');
 status.setAttribute('aria-live', 'polite');
 status.hidden = true;
 const list = el('div', 'hbr-drawer-list');
 list.id = 'hubbotReportsList';
 drawer.append(head, tools, status, list);
 closeBtn.addEventListener('click', () => closeHubBotReportsDrawer(true));
 refreshBtn.addEventListener('click', () => { void loadHubBotReports({ force: true }); });
 archiveBtn.addEventListener('click', () => {
  hubBotReportsState.archived = !hubBotReportsState.archived;
  hubBotReportsState.listDirty = false;
  renderHubBotReportsList();
  void loadHubBotReports({ force: true });
 });
 searchInput.addEventListener('input', () => {
  clearTimeout(hubBotReportsState.searchTimer);
  hubBotReportsState.searchTimer = setTimeout(() => {
   hubBotReportsState.searchTimer = null;
   hubBotReportsState.query = text(searchInput.value);
   void loadHubBotReports({ force: true });
  }, 250);
 });
 searchInput.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || event.defaultPrevented) return;
  if (text(searchInput.value).trim()) {
   event.preventDefault();
   event.stopPropagation();
   searchInput.value = '';
   hubBotReportsState.query = '';
   void loadHubBotReports({ force: true });
  }
 });
 hbrDrawerHost().append(drawer);
 return drawer;
}
function openHubBotReportsDrawer() {
 const drawer = hbrEnsureDrawer();
 hbrEnsureToolbarButton();
 const st = hubBotReportsState;
 st.open = true;
 st.returnFocus = (document.activeElement && document.activeElement !== document.body && typeof document.activeElement.focus === 'function') ? document.activeElement : null;
 drawer.hidden = false;
 const launchBtn = $('ktmHubBotReportsBtn');
 if (launchBtn) launchBtn.setAttribute('aria-expanded', 'true');
 requestAnimationFrame(() => {
  if (!st.open) return;
  drawer.classList.add('is-open');
  const closeBtn = $('hubbotReportsClose');
  if (closeBtn) closeBtn.focus();
 });
 renderHubBotReportsList();
 void loadHubBotReports({ force: true });
}
function closeHubBotReportsDrawer(restoreFocus = true) {
 const drawer = $('hubbotReportsDrawer');
 const st = hubBotReportsState;
 st.open = false;
 st.listDeferred = false;
 st.renderSig = '';
 clearTimeout(st.searchTimer);
 st.searchTimer = null;
 const launchBtn = $('ktmHubBotReportsBtn');
 if (launchBtn) launchBtn.setAttribute('aria-expanded', 'false');
 if (drawer) { drawer.classList.remove('is-open'); drawer.hidden = true; }
 if (restoreFocus) {
  const target = st.returnFocus || launchBtn;
  st.returnFocus = null;
  if (target && document.contains(target) && typeof target.focus === 'function') {
   requestAnimationFrame(() => { try { target.focus(); } catch {} });
  }
 } else {
  st.returnFocus = null;
 }
}
// --- Reports data ---
function loadHubBotReports({ force = false, silent = false } = {}) {
 const st = hubBotReportsState;
 if (st.inFlight) return st.inFlight;
 if (st.unsupported && !force) { renderHubBotReportsList(); return Promise.resolve(); }
 const params = new URLSearchParams();
 params.set('status', st.archived ? 'archived' : 'published');
 params.set('limit', String(HUBBOT_REPORTS_LIMIT));
 if (text(st.query).trim()) params.set('q', text(st.query).trim());
 if (st.category && st.category !== 'all') params.set('category', st.category);
 st.loading = true;
 if (!silent) renderHubBotReportsList();
 const promise = api('/api/hubbot/reports?' + params.toString()).then(data => {
  const rawRows = data && Array.isArray(data.reports) ? data.reports : (Array.isArray(data) ? data : []);
  st.rows = rawRows.filter(row => row && row.id != null);
  st.unsupported = false;
  st.error = '';
 }).catch(error => {
  if (error && error.status === 404) { st.unsupported = true; st.rows = []; return; }
  st.rows = [];
  st.error = text(error && error.message) || t('보고서를 불러오지 못했습니다.', 'Could not load reports.');
 }).finally(() => {
  st.inFlight = null;
  st.loading = false;
  st.listDirty = false;
  renderHubBotReportsList();
 });
 st.inFlight = promise;
 return promise;
}
function scheduleHubBotReportsRefresh(delay = 260) {
 const st = hubBotReportsState;
 clearTimeout(st.refreshTimer);
 st.refreshTimer = setTimeout(() => { st.refreshTimer = null; void loadHubBotReports({ silent: true }); }, delay);
}
function hbrEmptyNode(titleText, bodyText, actionBtn) {
 const empty = el('div', 'hbr-empty');
 empty.append(el('p', 'hbr-empty-title', titleText));
 if (bodyText) empty.append(el('p', 'hbr-empty-body', bodyText));
 if (actionBtn) empty.append(actionBtn);
 return empty;
}
function hbrBuildListCard(report) {
 const card = el('button', 'hbr-card');
 card.type = 'button';
 card.dataset.reportId = String(report.id);
 const cat = hbrCategoryFor(report.category);
 const top = el('div', 'hbr-card-top');
 top.append(hbrBuildBadge(cat));
 if (report.has_html) top.append(el('span', 'hbr-html-badge', 'HTML'));
 if (text(report.status) === 'archived') top.append(el('span', 'hbr-archived-chip', t('보관됨', 'Archived')));
 top.append(el('span', 'hbr-card-time', relative(report.created_at)));
 const title = el('strong', 'hbr-card-title', report.title);
 const summaryText = text(report.summary).trim();
 const summary = el('p', 'hbr-card-summary', summaryText || t('요약이 없는 보고서입니다. 열어서 본문을 확인하세요.', 'No summary. Open the report to read the full body.'));
 const meta = el('div', 'hbr-card-meta');
 const metaBits = [hbrBodyLenLabel(report)];
 const sections = hbrSectionsCount(report);
 if (sections) metaBits.push(sections + t(' 섹션', sections === 1 ? ' section' : ' sections'));
 meta.append(el('span', '', metaBits.join(' · ')));
 const stamp = hbrFullStamp(report.created_at);
 if (stamp) meta.append(el('span', 'hbr-card-stamp', stamp));
 card.append(top, title, summary, meta);
 const label = hbrCategoryLabel(cat) + ' · ' + text(report.title) + ' · ' + t('보고서 열기', 'Open report');
 card.setAttribute('aria-label', label);
 card.addEventListener('click', () => openHubBotReportViewer(Number(report.id)));
 return card;
}
function hbrListSignature() {
 const st = hubBotReportsState;
 return [
  st.archived ? 'arch' : 'pub', st.category, text(st.query).trim(),
  st.loading ? 'L' : '', st.unsupported ? 'U' : '', st.error ? 'E' : '',
  ...st.rows.map(row => text(row.id) + ':' + text(row.status) + ':' + text(row.updated_at)),
 ].join('|');
}
function renderHubBotReportsList() {
 const st = hubBotReportsState;
 const drawer = $('hubbotReportsDrawer');
 if (!drawer || !st.open) return;
 const title = $('hubbotReportsTitle');
 const sub = $('hubbotReportsSub');
 const searchInput = $('hubbotReportsSearch');
 const chips = $('hubbotReportsChips');
 const archiveBtn = $('hubbotReportsArchiveToggle');
 const refreshBtn = $('hubbotReportsRefresh');
 const status = $('hubbotReportsStatus');
 const list = $('hubbotReportsList');
 if (!title || !sub || !searchInput || !chips || !archiveBtn || !refreshBtn || !status || !list) return;
 // Chrome labels refresh on every pass so a language switch heals on the next tick.
 title.textContent = st.archived ? t('보관된 보고서', 'Archived Reports') : t('허브봇 보고서', 'HubBot Reports');
 sub.textContent = st.archived
  ? t('보관했다가 복원할 수 있는 보고서입니다.', 'Reports archived for later reference.')
  : t('허브봇이 정리한 브리핑 · 분석 · 장애 · 진행 · 결정 기록', 'Briefings, analysis, incidents, progress and decisions authored by HubBot');
 if (document.activeElement !== searchInput) {
  searchInput.placeholder = t('보고서 검색 (제목 · 요약 · 본문)', 'Search reports (title · summary · body)');
 }
 searchInput.setAttribute('aria-label', t('보고서 검색', 'Search reports'));
 const chipDefs = [{ id: 'all', label: t('전체', 'All') }, ...HUBBOT_REPORT_CATEGORIES.map(cat => ({ id: cat.id, label: hbrCategoryLabel(cat) }))];
 if (!chipDefs.some(chip => chip.id === st.category)) st.category = 'all';
 if (!chips.childNodes.length || chips.childElementCount !== chipDefs.length) {
  chips.replaceChildren();
  for (const chipDef of chipDefs) {
   const chip = el('button', 'hbr-chip');
   chip.type = 'button';
   chip.dataset.hbrCategory = chipDef.id;
   chip.addEventListener('click', () => {
    if (st.category === chipDef.id) return;
    st.category = chipDef.id;
    renderHubBotReportsList();
    void loadHubBotReports({ force: true });
   });
   chips.append(chip);
  }
 }
 for (const chip of [...chips.children]) {
  const chipDef = chipDefs.find(def => def.id === chip.dataset.hbrCategory) || chipDefs[0];
  setKubBtnLabel(chip, chipDef.label);
  chip.setAttribute('aria-pressed', String(st.category === chipDef.id));
 }
 archiveBtn.textContent = st.archived ? t('게시 중 보기', 'View published') : t('보관함', 'Archive');
 archiveBtn.setAttribute('aria-pressed', String(st.archived));
 setKubBtnLabel(refreshBtn, t('새로고침', 'Refresh'));
 refreshBtn.setAttribute('aria-label', t('보고서 목록 새로고침', 'Refresh reports list'));
 const sig = hbrListSignature();
 if (sig === st.renderSig) return;
 st.renderSig = sig;
 // SSE focus protection: never stomp a text selection or the focused card.
 if (st.listDeferred || hasSelectionInside(list)) { st.listDeferred = true; return; }
 const hadFocusInside = list.contains(document.activeElement);
 const focusedId = hadFocusInside ? text(document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.reportId : '') : '';
 const scrollTop = list.scrollTop;
 list.replaceChildren();
 status.hidden = true;
 status.textContent = '';
 status.classList.remove('error');
 if (st.loading && !st.rows.length) {
  list.append(el('p', 'hbr-loading', t('보고서를 불러오는 중입니다…', 'Loading reports…')));
  return;
 }
 if (st.unsupported) {
  list.append(hbrEmptyNode(
   t('보고서를 지원하지 않는 허브입니다.', 'This hub does not support reports yet.'),
   t('연결된 허브를 최신 버전으로 업데이트하면 허브봇 보고서를 여기서 볼 수 있습니다.', 'Update the connected hub to the latest version to see HubBot reports here.'),
   null
  ));
  return;
 }
 if (st.error) {
  status.textContent = st.error;
  status.classList.add('error');
  status.hidden = false;
  list.append(hbrEmptyNode(t('보고서를 불러오지 못했습니다.', 'Could not load reports.'), t('새로고침을 눌러 다시 시도하세요.', 'Try again with the refresh button.'), null));
  return;
 }
 if (!st.rows.length) {
  if (text(st.query).trim()) {
   list.append(hbrEmptyNode(
    t('검색어와 일치하는 보고서가 없습니다.', 'No reports match your search.'),
    t('다른 검색어나 필터로 시도해 보세요.', 'Try a different keyword or filter.'),
    null
   ));
  } else if (st.archived) {
   list.append(hbrEmptyNode(t('보관된 보고서가 없습니다.', 'No archived reports.'), t('게시 중 보기로 돌아가면 활성 보고서를 확인할 수 있습니다.', 'Switch back to published to see active reports.'), null));
  } else if (st.category !== 'all') {
   list.append(hbrEmptyNode(t('이 분류의 보고서가 없습니다.', 'No reports in this category.'), t('전체 필터로 돌아가면 모든 보고서를 볼 수 있습니다.', 'Switch to All to see every report.'), null));
  } else {
   list.append(hbrEmptyNode(
    t('아직 보고서가 없습니다.', 'No reports yet.'),
    t('허브봇에게 자료 정리나 상황 분석을 맡기면 결과가 보고서로 여기에 쌓입니다.', 'Ask HubBot to research or analyze something and the result lands here as a report.'),
    null
   ));
  }
  return;
 }
 for (const report of st.rows) list.append(hbrBuildListCard(report));
 list.scrollTop = scrollTop;
 if (hadFocusInside && focusedId) {
  const nextFocus = list.querySelector('[data-report-id="' + focusedId + '"]');
  if (nextFocus) nextFocus.focus();
 }
}
function hbrFlushDeferredList() {
 const st = hubBotReportsState;
 if (!st.listDeferred || !st.open) return;
 const list = $('hubbotReportsList');
 if (!list || hasSelectionInside(list)) return;
 st.listDeferred = false;
 renderHubBotReportsList();
}
document.addEventListener('pointerup', () => hbrFlushDeferredList(), true);
document.addEventListener('selectionchange', () => hbrFlushDeferredList());
// --- Document viewer modal ---
function hbrEnsureViewer() {
 let dlg = $('hubbotReportViewer');
 if (dlg) return dlg;
 dlg = document.createElement('dialog');
 dlg.id = 'hubbotReportViewer';
 dlg.className = 'hbr-viewer';
 dlg.setAttribute('aria-labelledby', 'hubbotReportViewerTitle');
 const shell = el('div', 'hbr-viewer-shell');
 const head = el('header', 'hbr-viewer-head');
 const headTop = el('div', 'hbr-viewer-head-top');
 const badgeSlot = el('div', 'hbr-viewer-badge-slot');
 badgeSlot.id = 'hubbotReportViewerBadge';
 const acts = el('div', 'hbr-viewer-acts');
 const copyBtn = el('button', 'hbr-viewer-act');
 copyBtn.type = 'button';
 copyBtn.id = 'hubbotReportViewerCopy';
 const copyIco = el('span', 'kub-ico-slot');
 copyIco.setAttribute('aria-hidden', 'true');
 copyIco.append(createKubaiIcon('save', { size: 'sm' }));
 copyBtn.append(copyIco, el('span', 'kub-lbl'));
 const archiveBtn = el('button', 'hbr-viewer-act');
 archiveBtn.type = 'button';
 archiveBtn.id = 'hubbotReportViewerArchive';
 const archiveIco = el('span', 'kub-ico-slot');
 archiveIco.setAttribute('aria-hidden', 'true');
 archiveIco.append(createKubaiIcon('download', { size: 'sm' }));
 archiveBtn.append(archiveIco, el('span', 'kub-lbl'));
 const closeBtn = el('button', 'hbr-viewer-close');
 closeBtn.type = 'button';
 closeBtn.textContent = '×';
 closeBtn.id = 'hubbotReportViewerClose';
 closeBtn.setAttribute('aria-label', t('보고서 닫기', 'Close report'));
 acts.append(copyBtn, archiveBtn, closeBtn);
 headTop.append(badgeSlot, acts);
 const title = el('h2', 'hbr-viewer-title');
 title.id = 'hubbotReportViewerTitle';
 const meta = el('p', 'hbr-viewer-meta');
 meta.id = 'hubbotReportViewerMeta';
 head.append(headTop, title, meta);
 const summary = el('div', 'hbr-viewer-summary');
 summary.id = 'hubbotReportViewerSummary';
 summary.hidden = true;
 const tools = el('div', 'hbr-viewer-tools');
 tools.id = 'hubbotReportViewerTools';
 tools.hidden = true;
 const body = el('div', 'hbr-viewer-body');
 body.id = 'hubbotReportViewerBody';
 const status = el('div', 'hbr-viewer-status');
 status.id = 'hubbotReportViewerStatus';
 status.setAttribute('role', 'status');
 status.setAttribute('aria-live', 'polite');
 status.hidden = true;
 shell.append(head, summary, tools, body, status);
 dlg.append(shell);
 copyBtn.addEventListener('click', () => {
  const report = hubBotReportsState.viewerReport;
  if (!report) return;
  void copyPlainText(text(report.body_md), copyBtn);
 });
 archiveBtn.addEventListener('click', () => { void hbrToggleViewerArchive(); });
 closeBtn.addEventListener('click', () => { if (dlg.open) dlg.close(); });
 dlg.addEventListener('click', event => { if (event.target === dlg && dlg.open) dlg.close(); });
 dlg.addEventListener('close', () => {
  const st = hubBotReportsState;
  st.viewerId = 0;
  st.viewerReport = null;
  st.viewerLoading = false;
  st.viewerError = '';
  st.viewerBusy = false;
  st.viewerMode = '';
  const focusTarget = st.viewerReturnFocus;
  st.viewerReturnFocus = null;
  if (focusTarget && document.contains(focusTarget) && typeof focusTarget.focus === 'function') focusTarget.focus();
  if (st.listDirty && st.open) { st.listDirty = false; scheduleHubBotReportsRefresh(0); }
 });
 document.body.append(dlg);
 return dlg;
}
function openHubBotReportViewer(reportId) {
 const idNum = Number(reportId);
 if (!Number.isInteger(idNum) || idNum <= 0) return;
 const dlg = hbrEnsureViewer();
 const st = hubBotReportsState;
 const isNewOpen = !dlg.open;
 st.viewerId = idNum;
 st.viewerReport = null;
 st.viewerLoading = true;
 st.viewerError = '';
 st.viewerMode = '';
 if (isNewOpen) {
  st.viewerReturnFocus = (document.activeElement && document.activeElement !== document.body && typeof document.activeElement.focus === 'function') ? document.activeElement : null;
  dlg.showModal();
 }
 hbrRenderViewer();
 api('/api/hubbot/reports/' + idNum).then(data => {
  if (st.viewerId !== idNum) return;
  st.viewerReport = data && data.report && typeof data.report === 'object' ? data.report : null;
  st.viewerError = st.viewerReport ? '' : 'empty';
 }).catch(error => {
  if (st.viewerId !== idNum) return;
  st.viewerError = error && error.status === 404 ? 'not_found' : (text(error && error.message) || 'load_failed');
 }).finally(() => {
  if (st.viewerId !== idNum) return;
  st.viewerLoading = false;
  hbrRenderViewer();
 });
}
function hbrToggleViewerArchive() {
 const st = hubBotReportsState;
 const report = st.viewerReport;
 if (!report || st.viewerBusy) return Promise.resolve();
 const idNum = Number(report.id);
 const nextStatus = text(report.status) === 'archived' ? 'published' : 'archived';
 st.viewerBusy = true;
 hbrRenderViewer();
 return api('/api/hubbot/reports/' + idNum, { method: 'PATCH', body: JSON.stringify({ status: nextStatus }) }).then(data => {
  st.viewerReport = data && data.report && typeof data.report === 'object' ? data.report : { ...report, status: nextStatus };
  showToast(nextStatus === 'archived' ? t('보고서를 보관했습니다.', 'Report archived.') : t('보고서를 복원했습니다.', 'Report restored.'), 'success');
  st.listDirty = true;
  if (st.open) scheduleHubBotReportsRefresh(300);
 }).catch(error => {
  showToast(text(error && error.message) || t('보고서 상태를 변경하지 못했습니다.', 'Could not change the report status.'), 'error');
 }).finally(() => {
  st.viewerBusy = false;
  hbrRenderViewer();
 });
}
// --- HTML report body (T1): sandboxed iframe, never markup injection ---
function hbrReportHasHtml(report) {
 return Boolean(report && report.has_html && text(report.body_html));
}
function hbrSafeHtmlFileName(title) {
 const cleaned = text(title).replace(/[\\/:*?"<>|\r\n]+/g, ' ').replace(/\s+/g, ' ').trim();
 return (cleaned || t('허브봇 보고서', 'hubbot-report')).slice(0, 120);
}
function hbrRenderHtmlBody(container, report) {
 container.replaceChildren();
 const frame = document.createElement('iframe');
 frame.className = 'hbr-html-frame';
 // sandbox="" blocks every capability (scripts, forms, navigation) while
 // still rendering the document; srcdoc assignment is plain property
 // assignment, so report markup is never parsed into the dashboard DOM.
 frame.setAttribute('sandbox', '');
 frame.setAttribute('referrerpolicy', 'no-referrer');
 frame.setAttribute('title', text(report.title) || t('보고서 HTML 본문', 'Report HTML body'));
 frame.srcdoc = text(report.view_html || report.body_html);
 container.append(frame);
}
function hbrDownloadHtml(report) {
 const html = text(report && (report.view_html || report.body_html));
 if (!html) return;
 try {
  const blob = new Blob([html], { type: 'text/html' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = hbrSafeHtmlFileName(report.title) + '.html';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => { try { URL.revokeObjectURL(url); } catch {} }, 4000);
  showToast(t('HTML 파일을 내려받았습니다.', 'Downloaded the HTML file.'), 'success');
 } catch {
  showToast(t('HTML 파일을 내려받지 못했습니다.', 'Could not download the HTML file.'), 'error');
 }
}
function hbrBuildModeChip(mode, active, label) {
 const chip = el('button', 'hbr-mode-chip' + (active ? ' is-active' : ''));
 chip.type = 'button';
 chip.textContent = label;
 chip.setAttribute('aria-pressed', String(active));
 chip.addEventListener('click', () => {
  if (hubBotReportsState.viewerMode === mode) return;
  hubBotReportsState.viewerMode = mode;
  hbrRenderViewer();
 });
 return chip;
}
function hbrRenderViewerTools(report) {
 const tools = $('hubbotReportViewerTools');
 if (!tools) return;
 tools.replaceChildren();
 const st = hubBotReportsState;
 const hasMd = Boolean(text(report.body_md).trim());
 if (hasMd) {
  const modes = el('div', 'hbr-mode-toggle');
  modes.setAttribute('role', 'group');
  modes.setAttribute('aria-label', t('본문 표시 방식', 'Body display mode'));
  modes.append(
   hbrBuildModeChip('html', st.viewerMode === 'html', 'HTML'),
   hbrBuildModeChip('md', st.viewerMode === 'md', t('마크다운', 'Markdown')),
  );
  tools.append(modes);
 }
 const acts = el('div', 'hbr-viewer-tools-acts');
 const viewUrl = text(report.html_view_url);
 if (viewUrl) {
  const openLink = document.createElement('a');
  openLink.className = 'hbr-viewer-act hbr-html-open';
  openLink.href = viewUrl;
  openLink.target = '_blank';
  openLink.rel = 'noopener noreferrer';
  openLink.textContent = t('새 탭 열기', 'Open in new tab');
  openLink.setAttribute('aria-label', t('보고서 HTML 새 탭에서 열기', 'Open the report HTML in a new tab'));
  acts.append(openLink);
 }
 const downloadBtn = el('button', 'hbr-viewer-act hbr-html-download');
 downloadBtn.type = 'button';
 downloadBtn.textContent = t('HTML 다운로드', 'Download HTML');
 downloadBtn.setAttribute('aria-label', t('보고서 HTML 파일로 내려받기', 'Download the report as an HTML file'));
 downloadBtn.addEventListener('click', () => hbrDownloadHtml(report));
 acts.append(downloadBtn);
 tools.append(acts);
 tools.hidden = false;
}
function hbrRenderViewer() {
 const st = hubBotReportsState;
 const dlg = $('hubbotReportViewer');
 if (!dlg || !st.viewerId) return;
 const badgeSlot = $('hubbotReportViewerBadge');
 const title = $('hubbotReportViewerTitle');
 const meta = $('hubbotReportViewerMeta');
 const summary = $('hubbotReportViewerSummary');
 const body = $('hubbotReportViewerBody');
 const status = $('hubbotReportViewerStatus');
 const copyBtn = $('hubbotReportViewerCopy');
 const archiveBtn = $('hubbotReportViewerArchive');
 if (!badgeSlot || !title || !meta || !summary || !body || !status || !copyBtn || !archiveBtn) return;
 const report = st.viewerReport;
 title.textContent = report ? text(report.title) : (st.viewerLoading ? t('불러오는 중…', 'Loading…') : t('허브봇 보고서', 'HubBot Report'));
 badgeSlot.replaceChildren();
 if (report) {
  badgeSlot.append(hbrBuildBadge(hbrCategoryFor(report.category)));
  if (text(report.status) === 'archived') badgeSlot.append(el('span', 'hbr-archived-chip', t('보관됨', 'Archived')));
 }
 const metaBits = [];
 if (report) {
  const created = hbrFullStamp(report.created_at);
  if (created) metaBits.push(t('생성 ', 'Created ') + created);
  const updated = hbrFullStamp(report.updated_at);
  if (updated && text(report.updated_at) !== text(report.created_at)) metaBits.push(t('갱신 ', 'Updated ') + updated);
  const lenBits = [hbrBodyLenLabel(report)];
  const sections = hbrSectionsCount(report);
  if (sections) lenBits.push(sections + t(' 섹션', sections === 1 ? ' section' : ' sections'));
  metaBits.push(lenBits.join(' · '));
 }
 meta.textContent = metaBits.join(' · ');
 meta.hidden = !metaBits.length;
 setKubBtnLabel(copyBtn, t('마크다운 복사', 'Copy Markdown'));
 copyBtn.setAttribute('aria-label', t('보고서 마크다운 복사', 'Copy report Markdown'));
 copyBtn.disabled = !report || st.viewerBusy;
 const archived = report ? text(report.status) === 'archived' : false;
 setKubBtnLabel(archiveBtn, archived ? t('복원', 'Restore') : t('보관', 'Archive'));
 archiveBtn.setAttribute('aria-label', archived ? t('보고서를 게시 중으로 복원', 'Restore the report to published') : t('보고서를 보관함으로 이동', 'Archive the report'));
 archiveBtn.disabled = !report || st.viewerBusy;
 archiveBtn.setAttribute('aria-busy', String(st.viewerBusy));
 summary.replaceChildren();
 summary.hidden = true;
 if (report && text(report.summary).trim()) {
  summary.append(el('span', 'hbr-viewer-summary-label', t('요약', 'Summary')));
  const summaryText = el('p', 'hbr-viewer-summary-text');
  summaryText.textContent = text(report.summary).trim();
  summary.append(summaryText);
  summary.hidden = false;
 }
 status.hidden = true;
 status.textContent = '';
 status.classList.remove('error');
 if (st.viewerLoading) {
  body.replaceChildren();
  body.append(el('p', 'hbr-loading', t('보고서 본문을 불러오는 중입니다…', 'Loading report body…')));
  return;
 }
 if (!report) {
  body.replaceChildren();
  if (st.viewerError === 'not_found') {
   status.textContent = t('보고서를 찾을 수 없습니다. 삭제되었거나 이 허브에 없는 보고서입니다.', 'Report not found. It may have been deleted or belongs to another hub.');
   status.classList.add('error');
   status.hidden = false;
   body.append(hbrEmptyNode(t('보고서를 찾을 수 없습니다.', 'Report not found.'), t('목록으로 돌아가 새로고침해 보세요.', 'Go back to the list and refresh.'), null));
  } else if (st.viewerError) {
   status.textContent = st.viewerError === 'empty' ? t('보고서 응답이 비어 있습니다.', 'The hub returned an empty report.') : st.viewerError;
   status.classList.add('error');
   status.hidden = false;
  }
  return;
 }
 const hasHtml = hbrReportHasHtml(report);
 if (!st.viewerMode) st.viewerMode = hasHtml ? 'html' : 'md';
 if (!hasHtml) st.viewerMode = 'md';
 const toolsRow = $('hubbotReportViewerTools');
 if (toolsRow) toolsRow.hidden = true;
 if (hasHtml) hbrRenderViewerTools(report);
 if (st.viewerMode === 'html' && hasHtml) {
  hbrRenderHtmlBody(body, report);
  return;
 }
 hbrRenderMarkdownBody(body, report.body_md);
}
// --- Safe DOM markdown renderer (no markup injection APIs) ---
function hbrStripRawHtmlTags(raw) {
 // Report bodies are plain Markdown: raw HTML-ish tags are dropped before the
 // inline renderer runs so tag-like input can never survive into text nodes.
 return text(raw).replace(/<\/?[a-zA-Z][^<>\n]*>/g, '');
}
function hbrBuildHeading(level, content) {
 // Map #..#### onto h2..h5: the dialog title already acts as the document h1.
 const tag = ['h2', 'h2', 'h3', 'h4', 'h5'][Math.min(4, Math.max(1, level))];
 const node = el(tag, 'hbr-heading hbr-h' + Math.min(4, Math.max(1, level)));
 appendInlineRich(node, hbrStripRawHtmlTags(content));
 return node;
}
function hbrBuildCodeBlock(lang, codeText) {
 const wrap = el('div', 'hbr-code');
 if (lang) wrap.append(el('span', 'hbr-code-lang', lang));
 const pre = el('pre', 'hbr-pre');
 pre.append(el('code', '', codeText));
 wrap.append(pre);
 return wrap;
}
function hbrBuildTable(headers, aligns, rows) {
 const wrap = el('div', 'hbr-table-wrap');
 const table = el('table', 'hbr-table');
 const thead = document.createElement('thead');
 const headRow = document.createElement('tr');
 const colCount = Math.max(headers.length, aligns.length, ...rows.map(row => row.length));
 for (let c = 0; c < colCount; c++) {
  const th = document.createElement('th');
  if (aligns[c] && aligns[c] !== 'left') th.style.textAlign = aligns[c];
  appendInlineRich(th, hbrStripRawHtmlTags(headers[c] ?? ''));
  headRow.append(th);
 }
 thead.append(headRow);
 table.append(thead);
 if (rows.length) {
  const tbody = document.createElement('tbody');
  for (const row of rows) {
   const tr = document.createElement('tr');
   for (let c = 0; c < colCount; c++) {
    const td = document.createElement('td');
    if (aligns[c] && aligns[c] !== 'left') td.style.textAlign = aligns[c];
    appendInlineRich(td, hbrStripRawHtmlTags(row[c] ?? ''));
    tr.append(td);
   }
   tbody.append(tr);
  }
  table.append(tbody);
 }
 wrap.append(table);
 return wrap;
}
function hbrRenderMarkdownBody(container, mdSource) {
 container.replaceChildren();
 const src = text(mdSource).replace(/\r\n?/g, '\n');
 if (!src.trim()) {
  container.append(el('p', 'hbr-empty-note', t('본문이 비어 있는 보고서입니다.', 'This report has an empty body.')));
  return;
 }
 const lines = src.split('\n');
 let i = 0;
 let paragraphBuf = [];
 const flushParagraph = () => {
  if (!paragraphBuf.length) return;
  const joined = paragraphBuf.join('\n').trim();
  paragraphBuf = [];
  if (!joined) return;
  const p = el('p', 'hbr-p');
  appendInlineRich(p, hbrStripRawHtmlTags(joined));
  container.append(p);
 };
 while (i < lines.length) {
  const line = lines[i];
  // Fenced code block. The closer must use the same fence character and be at
  // least as long as the opener, otherwise the rest of the document is code.
  const fence = /^\s*(`{3,}|~{3,})\s*(\S*)\s*$/.exec(line);
  if (fence) {
   flushParagraph();
   const fenceChar = fence[1][0];
   const fenceLen = fence[1].length;
   const lang = text(fence[2]).trim().toLowerCase();
   const closing = new RegExp('^\\s*\\' + fenceChar + '{' + fenceLen + ',}\\s*$');
   const codeLines = [];
   i++;
   while (i < lines.length && !closing.test(lines[i])) {
    codeLines.push(lines[i]);
    i++;
   }
   if (i < lines.length) i++;
   container.append(hbrBuildCodeBlock(lang, codeLines.join('\n')));
   continue;
  }
  // ATX heading.
  const heading = /^(#{1,4})\s+(.+?)\s*#*\s*$/.exec(line);
  if (heading) {
   flushParagraph();
   container.append(hbrBuildHeading(heading[1].length, heading[2]));
   i++;
   continue;
  }
  // Horizontal rule.
  if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
   flushParagraph();
   container.append(el('hr', 'hbr-hr'));
   i++;
   continue;
  }
  // GFM table.
  if (line.includes('|') && i + 1 < lines.length) {
   const headCells = splitMdTableRow(line);
   const aligns = headCells && headCells.length >= 2 ? parseMdTableAlign(lines[i + 1]) : null;
   if (aligns && Math.abs(headCells.length - aligns.length) <= 1) {
    flushParagraph();
    const rows = [];
    i += 2;
    while (i < lines.length) {
     const nextLine = lines[i];
     if (!nextLine.trim() || !nextLine.includes('|') || /^\s*```/.test(nextLine)) break;
     const rowCells = splitMdTableRow(nextLine);
     if (!rowCells || rowCells.length < 2) break;
     rows.push(rowCells);
     i++;
    }
    container.append(hbrBuildTable(headCells, aligns, rows));
    continue;
   }
  }
  // Blockquote.
  if (/^\s*>/.test(line)) {
   flushParagraph();
   const quoteLines = [];
   while (i < lines.length && /^\s*>/.test(lines[i])) {
    quoteLines.push(lines[i].replace(/^\s*>\s?/, ''));
    i++;
   }
   const quote = el('blockquote', 'hbr-quote');
   const joined = quoteLines.join('\n').trim();
   if (joined) appendInlineRich(quote, hbrStripRawHtmlTags(joined));
   container.append(quote);
   continue;
  }
  // Bullet list.
  if (/^\s*[-*•]\s+/.test(line)) {
   flushParagraph();
   const items = [];
   while (i < lines.length) {
    const itemMatch = /^\s*[-*•]\s+(.*)$/.exec(lines[i]);
    if (itemMatch) { items.push(itemMatch[1].trim()); i++; continue; }
    if (/^\s{2,}\S/.test(lines[i]) && items.length) { items[items.length - 1] += ' ' + lines[i].trim(); i++; continue; }
    break;
   }
   const ul = el('ul', 'hbr-list');
   for (const item of items) {
    const li = el('li', 'hbr-li');
    appendInlineRich(li, hbrStripRawHtmlTags(item));
    ul.append(li);
   }
   container.append(ul);
   continue;
  }
  // Ordered list.
  if (/^\s*\d{1,3}[.)]\s+/.test(line)) {
   flushParagraph();
   const items = [];
   while (i < lines.length) {
    const itemMatch = /^\s*\d{1,3}[.)]\s+(.*)$/.exec(lines[i]);
    if (itemMatch) { items.push(itemMatch[1].trim()); i++; continue; }
    if (/^\s{2,}\S/.test(lines[i]) && items.length) { items[items.length - 1] += ' ' + lines[i].trim(); i++; continue; }
    break;
   }
   const ol = el('ol', 'hbr-list');
   for (const item of items) {
    const li = el('li', 'hbr-li');
    appendInlineRich(li, hbrStripRawHtmlTags(item));
    ol.append(li);
   }
   container.append(ol);
   continue;
  }
  paragraphBuf.push(line);
  i++;
 }
 flushParagraph();
}
// --- Inline chat report cards ([[report:<id>|<title>]]) ---
function hbrBuildInlineCard(reportId, title) {
 const idNum = Number(reportId);
 const btn = el('button', 'hbr-inline-card');
 btn.type = 'button';
 const icoSlot = el('span', 'hbr-inline-ico');
 icoSlot.setAttribute('aria-hidden', 'true');
 icoSlot.append(createKubaiIcon('doc', { size: 'sm' }));
 const main = el('span', 'hbr-inline-main');
 const titleText = text(title).trim() || (t('허브봇 보고서', 'HubBot report') + ' #' + idNum);
 main.append(el('span', 'hbr-inline-title', titleText));
 main.append(el('span', 'hbr-inline-cta', t('보고서 열기', 'Open report')));
 btn.append(icoSlot, main);
 btn.setAttribute('aria-label', t('보고서 열기', 'Open report') + ': ' + titleText);
 btn.addEventListener('click', event => {
  event.stopPropagation();
  openHubBotReportViewer(idNum);
 });
 return btn;
}
function renderInlineReportCards(container, rawText) {
 // Splits rawText around [[report:<id>|<title>]] markers, renders the text
 // segments with the standard chat renderer and the markers as clickable
 // report card buttons. Returns the number of cards appended.
 const str = text(rawText);
 if (!str || !container) return 0;
 const parts = str.split(HUBBOT_REPORT_MARKER_SPLIT_RE);
 if (parts.length <= 1) return 0;
 let cards = 0;
 for (let idx = 0; idx < parts.length; idx++) {
  if (idx % 3 === 1) {
   const reportId = parts[idx];
   const title = parts[idx + 1] || '';
   container.append(hbrBuildInlineCard(reportId, title));
   cards++;
  } else if (idx % 3 === 0) {
   const segment = parts[idx].trim();
   if (segment) container.append(renderMentionParagraph(segment, null));
  }
 }
 return cards;
}
function hbrTryRenderReportMessage(rawText, bubbleEl = null) {
 const str = text(rawText);
 if (!str || !HUBBOT_REPORT_MARKER_RE.test(str)) return null;
 const wrap = el('div', 'hbr-inline-wrap');
 if (renderInlineReportCards(wrap, str) > 0) {
  if (bubbleEl) bubbleEl.classList.add('has-table');
  return wrap;
 }
 return null;
}
// --- SSE refresh (hubbot_reports_updated) ---
function handleHubBotReportsUpdatedEvent() {
 const st = hubBotReportsState;
 // Never re-render an open viewer modal on SSE ticks.
 if (st.viewerId) { st.listDirty = true; return; }
 if (!st.open) return;
 scheduleHubBotReportsRefresh();
}
window.handleHubBotReportsUpdated = handleHubBotReportsUpdatedEvent;
let hbrBoundStream = null;
function hbrBindReportsStream() {
 // The dashboard EventSource lives in the shared script scope (`source`).
 // Re-bind the reports listener whenever the hub reconnects with a new stream.
 try {
  const stream = (typeof source !== 'undefined' && source && typeof source.addEventListener === 'function') ? source : null;
  if (!stream || stream === hbrBoundStream) return;
  hbrBoundStream = stream;
  stream.addEventListener('hubbot_reports_updated', () => handleHubBotReportsUpdatedEvent());
 } catch {}
}
setInterval(hbrBindReportsStream, 2000);
hbrBindReportsStream();
// --- Global wiring ---
document.addEventListener('keydown', event => {
 if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
 if (!hubBotReportsState.open) return;
 // A dialog stacked above the messenger (the report viewer, settings, ...) owns
 // this Escape press: its native cancel handling closes it first.
 for (const dlg of document.querySelectorAll('dialog[open]')) {
  if (dlg.id !== 'messengerDialog') return;
 }
 event.preventDefault();
 event.stopPropagation();
 closeHubBotReportsDrawer(true);
});
hbrEnsureToolbarButton();
const hbrMessengerDlg = $('messengerDialog');
if (hbrMessengerDlg) {
 // Closing the messenger takes the in-dialog drawer with it: reset state so
 // Escape handling and stale focus targets do not linger.
 hbrMessengerDlg.addEventListener('close', () => {
  if (hubBotReportsState.open) closeHubBotReportsDrawer(false);
 });
}
if (document.readyState === 'loading') {
 document.addEventListener('DOMContentLoaded', () => hbrEnsureToolbarButton(), { once: true });
}
