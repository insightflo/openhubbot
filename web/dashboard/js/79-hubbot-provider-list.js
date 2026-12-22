// --- HubBot provider list, icon set & master-detail settings UI (start) ---
// Provider catalog stays server-driven: `cfg.providers` carries the per-provider
// `connected` / `connection_status` / `connection_hint` fields. The master list
// is created once inside #hubbotPanelSub (never rebuilt by ticks) so the search
// input keeps focus while rows can refresh in place on signature changes.
const HUBBOT_PROVIDER_OCX_ID = 'ocx-proxy';
const HUBBOT_PROVIDER_OAUTH_DIRECT_ID = 'oauth-direct';
const HUBBOT_PROVIDER_SVG_NS = 'http://www.w3.org/2000/svg';

let hubBotProviderUiWired = false;
let hubBotProviderDetail = null;
let hubBotProviderDetailSnapshot = null;
let hubBotProviderLastFocusId = '';
let hubBotApiDirtyAt = 0;
let hubBotOauthDirtyAt = 0;
let hubBotProviderMasterSig = '';
let hubBotProviderSubCardsSig = '';
let hubBotPendingProviderResync = false;
let hubBotResyncBrowseTab = 'hubbotTabSub';

function markHubBotApiDirty() {
 hubBotApiDirtyAt = Math.max(Date.now(), hubBotApiDirtyAt + 1);
}
function markHubBotOauthDirty() {
 hubBotOauthDirtyAt = Math.max(Date.now(), hubBotOauthDirtyAt + 1);
}

function hubBotProviderIconSvg(providerId) {
 const raw = text(providerId).trim().toLowerCase();
 const aliases = {
  'chatgpt-sub': 'openai',
  'claude-sub': 'anthropic',
  'anthropic-compat': 'anthropic',
  'grok-sub': 'xai',
  'gemini-sub': 'gemini',
  'kimi-coding': 'moonshot',
  'zhipu-bigmodel': 'zai',
 };
 const key = aliases[raw] || raw;
 const svg = document.createElementNS(HUBBOT_PROVIDER_SVG_NS, 'svg');
 svg.setAttribute('viewBox', '0 0 18 18');
 svg.setAttribute('width', '18');
 svg.setAttribute('height', '18');
 svg.setAttribute('fill', 'none');
 svg.setAttribute('stroke', 'currentColor');
 svg.setAttribute('stroke-width', '1.6');
 svg.setAttribute('stroke-linecap', 'round');
 svg.setAttribute('stroke-linejoin', 'round');
 svg.setAttribute('aria-hidden', 'true');
 svg.setAttribute('focusable', 'false');
 svg.classList.add('hubbot-prov-svg');
 const add = (tag, attrs) => {
  const node = document.createElementNS(HUBBOT_PROVIDER_SVG_NS, tag);
  for (const name of Object.keys(attrs)) node.setAttribute(name, attrs[name]);
  svg.append(node);
  return node;
 };
 const path = (d, attrs) => add('path', Object.assign({ d }, attrs || {}));
 switch (key) {
  case 'openai':
   path('M9 2.4 14 5.3v5.4L9 13.6 4 10.7V5.3z');
   path('M9 5.1 11.8 6.7v3.6L9 12 6.2 10.3V6.7z');
   add('circle', { cx: '9', cy: '8.5', r: '1.1', fill: 'currentColor', stroke: 'none' });
   break;
  case 'anthropic':
   path('M9 2.4v13.2');
   path('M2.4 9h13.2');
   path('M4.3 4.3l9.4 9.4');
   path('M13.7 4.3l-9.4 9.4');
   break;
  case 'xai':
   path('M3.4 4.2 14.6 13.8');
   path('M14.6 4.2 3.4 13.8');
   path('M6.6 4.2h4.8');
   add('circle', { cx: '9', cy: '9', r: '1.2', fill: 'currentColor', stroke: 'none' });
   break;
  case 'gemini':
   path('M9 2.2 10.6 7.4 15.8 9 10.6 10.6 9 15.8 7.4 10.6 2.2 9 7.4 7.4z');
   add('circle', { cx: '9', cy: '9', r: '.9', fill: 'currentColor', stroke: 'none' });
   break;
  case 'ocx-proxy':
   path('M9 2.2 14.8 5.5v7L9 15.8 3.2 12.5v-7z');
   path('M5.9 9h6.2');
   path('M10.1 7.1 12 9l-1.9 1.9');
   path('M7.9 10.9 6 9l1.9-1.9');
   add('circle', { cx: '9', cy: '9', r: '1.1', fill: 'currentColor', stroke: 'none' });
   break;
  case 'deepseek':
   path('M2.6 10.6c1.5-3 4.2-4.5 7.1-4.1 1.2.2 2.1.6 2.8 1.2l2.2-1.8-.7 3.4c-.2 2.6-2.5 4.5-5.5 4.5-2.8 0-5.2-1.4-5.9-3.2z');
   path('M5.2 8.3c1-.6 1.8-.8 2.8-.8');
   add('circle', { cx: '10.4', cy: '8.4', r: '.8', fill: 'currentColor', stroke: 'none' });
   break;
  case 'openrouter':
   path('M3 4.6h2.6l3.4 4.4h6');
   path('M3 13.4h2.6L9 9');
   add('circle', { cx: '14.6', cy: '9', r: '1.1', fill: 'currentColor', stroke: 'none' });
   add('circle', { cx: '3', cy: '4.6', r: '1' });
   add('circle', { cx: '3', cy: '13.4', r: '1' });
   break;
  case 'moonshot':
   path('M13.4 3.4a5.8 5.8 0 1 0 1.5 9.4 4.8 4.8 0 0 1-1.5-9.4z');
   add('circle', { cx: '12.8', cy: '4.6', r: '.7', fill: 'currentColor', stroke: 'none' });
   break;
  case 'zai':
   path('M4 4h10l-7 10h8');
   path('M4 14h2.2');
   path('M12 4h2');
   break;
  case 'qwen-cloud':
   path('M5.4 12.8a3.3 3.3 0 0 1 .2-6.5 4.5 4.5 0 0 1 8.4 1 2.8 2.8 0 0 1 .4 5.5z');
   path('M11.8 13.4 14.4 15.8');
   break;
  case 'minimax':
   path('M2.6 13.4V5.2l3.2 4.4L9 5.2l3.2 4.4 3.2-4.4v8.2');
   path('M5.8 13.4h6.4');
   break;
  case 'groq':
   path('M10.4 2.2 4.4 9.8h3.4l-.9 6 6.6-8.2h-3.6z', { fill: 'currentColor', stroke: 'none' });
   break;
  case 'cerebras':
   add('rect', { x: '3.6', y: '3.6', width: '10.8', height: '10.8', rx: '2' });
   add('rect', { x: '6.6', y: '6.6', width: '4.8', height: '4.8', rx: '.8' });
   path('M9 1.8v1.8M9 14.4v1.8M1.8 9h1.8M14.4 9h1.8');
   break;
  case 'opencode':
   path('M6.6 5.4 3.4 9l3.2 3.6');
   path('M11.4 5.4 14.6 9l-3.2 3.6');
   path('M10.1 4.4 7.9 13.6');
   break;
  case 'ollama':
   path('M5.4 6.2C4.6 4 4.8 3 5.8 2.8c1 0 1.6 1 2 2.4');
   path('M12.6 6.2c.8-2.2.6-3.2-.4-3.4-1 0-1.6 1-2 2.4');
   path('M5.4 6.2c-.4 1.8-.4 3.6.2 5.6.8 2.4 2 3.8 3.4 3.8s2.6-1.4 3.4-3.8c.6-2 .6-3.8.2-5.6');
   add('circle', { cx: '7.5', cy: '8.2', r: '.6', fill: 'currentColor', stroke: 'none' });
   add('circle', { cx: '10.5', cy: '8.2', r: '.6', fill: 'currentColor', stroke: 'none' });
   break;
  case 'oauth-direct':
   add('circle', { cx: '6', cy: '9', r: '2.6' });
   path('M8.6 9h6.4');
   path('M12.4 9v2.4');
   path('M14.8 9v2');
   add('circle', { cx: '6', cy: '9', r: '.8', fill: 'currentColor', stroke: 'none' });
   break;
  case 'web-search':
   add('circle', { cx: '8', cy: '8', r: '4.3' });
   path('M11.2 11.2 15 15');
   break;
  default:
   add('rect', { x: '3', y: '3.5', width: '12', height: '11', rx: '2.5' });
   add('circle', { cx: '9', cy: '7.4', r: '1.3' });
   path('M6.2 12.4c.7-1.3 1.6-2 2.8-2s2.1.7 2.8 2');
   break;
 }
 return svg;
}

function hubBotMatchOcxBaseUrl(value) {
 const raw = text(value).trim().toLowerCase();
 if (!raw) return false;
 return raw.includes('127.0.0.1') || raw.includes('localhost') || raw.includes(':8317') || raw.includes('ocx');
}

function hubBotActiveProviderId(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const provider = text(src.provider).trim();
 if (!provider || provider === 'none') return 'none';
 if (provider === 'oauth-bearer') {
  return hubBotMatchOcxBaseUrl(src.base_url || src.oauth_base_url) ? HUBBOT_PROVIDER_OCX_ID : HUBBOT_PROVIDER_OAUTH_DIRECT_ID;
 }
 return provider;
}

function hubBotProviderConnections(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const map = new Map();
 const raw = Array.isArray(src.providers) ? src.providers : [];
 for (const entry of raw) {
  if (!entry || typeof entry !== 'object') continue;
  const id = text(entry.id).trim();
  if (!id) continue;
  const status = text(entry.connection_status).trim().toLowerCase() || (entry.connected === true ? 'connected' : 'disconnected');
  const record = {
   id,
   label: text(entry.label).trim(),
   connected: entry.connected === true || status === 'connected',
   connection_status: status,
   connection_hint: text(entry.connection_hint).trim(),
   base_url: text(entry.base_url).trim(),
  };
  if (id === 'oauth-bearer') {
   const base = record.base_url || (text(src.provider).trim() === 'oauth-bearer' ? text(src.base_url).trim() : '');
   const target = hubBotMatchOcxBaseUrl(base) ? HUBBOT_PROVIDER_OCX_ID : HUBBOT_PROVIDER_OAUTH_DIRECT_ID;
   map.set(target, Object.assign({}, record, { id: target, base_url: base }));
   continue;
  }
  map.set(id, record);
 }
 return map;
}

function hubBotWebSearchKeyConfigured(cfg, flagKey, hintKey) {
 const src = hubBotPlainObject(cfg) || {};
 const flag = src[flagKey];
 return flag === true || flag === 'true' || Boolean(text(src[hintKey]).trim());
}

function hubBotProviderRows(cfg) {
 const rows = [];
 for (const p of HUBBOT_AUTH_PROVIDERS) {
  rows.push({
   id: p.id,
   kind: p.preset ? 'oauth' : 'sub',
   title: t(p.titleKo, p.titleEn),
   desc: t(p.descKo, p.descEn),
  });
 }
 rows.push({
  id: HUBBOT_PROVIDER_OAUTH_DIRECT_ID,
  kind: 'oauth',
  title: t('OAuth / 구독 토큰 직접 연결', 'OAuth / Direct subscription token'),
  desc: t('발급받은 구독 토큰과 엔드포인트를 직접 입력합니다.', 'Paste an issued subscription token and endpoint.'),
 });
 rows.push({
  id: 'web-search',
  kind: 'websearch',
  title: t('웹 검색 (Firecrawl / Tavily)', 'Web Search (Firecrawl / Tavily)'),
  desc: t('Firecrawl 또는 Tavily 키로 웹 검색을 연결합니다.', 'Connect web search with a Firecrawl or Tavily key.'),
 });
 for (const entry of hubBotProviderCatalog(cfg)) {
  rows.push({
   id: entry.id,
   kind: 'api',
   title: entry.label || entry.id,
   desc: entry.model ? t('기본 모델 ', 'Default model ') + entry.model : entry.id,
   baseUrl: entry.baseUrl,
   model: entry.model,
  });
 }
 if (!rows.some(row => row.id === 'opencode')) {
  const def = HUBBOT_PROVIDER_DEFAULTS.opencode || { baseUrl: '', model: '' };
  rows.push({
   id: 'opencode',
   kind: 'api',
   title: t('OpenCode Zen (무료 모델)', 'OpenCode Zen (free models)'),
   desc: def.model ? t('기본 모델 ', 'Default model ') + def.model : 'opencode',
   baseUrl: def.baseUrl,
   model: def.model,
  });
 }
 return rows;
}

function hubBotProviderRowState(cfg, row, connMap) {
 if (row.kind === 'websearch') {
  const firecrawl = hubBotWebSearchKeyConfigured(cfg, 'has_firecrawl_api_key', 'firecrawl_api_key_hint');
  const tavily = hubBotWebSearchKeyConfigured(cfg, 'has_tavily_api_key', 'tavily_api_key_hint');
  if (firecrawl || tavily) {
   const names = [];
   if (firecrawl) names.push('Firecrawl');
   if (tavily) names.push('Tavily');
   return { connected: true, tone: 'is-ok', label: t('연결됨', 'Connected'), hint: names.join(' · ') };
  }
  return { connected: false, tone: 'is-off', label: t('미연결', 'Not connected'), hint: row.desc };
 }
 const info = connMap.get(row.id);
 if (info) {
  if (info.connected || info.connection_status === 'connected') {
   return { connected: true, tone: 'is-ok', label: t('연결됨', 'Connected'), hint: info.connection_hint || row.desc };
  }
  if (info.connection_status === 'installed') {
   return { connected: false, tone: 'is-warn', label: t('설치됨', 'Installed'), hint: info.connection_hint || row.desc };
  }
  return { connected: false, tone: 'is-off', label: t('미연결', 'Not connected'), hint: info.connection_hint || row.desc };
 }
 if (row.kind === 'sub') {
  const st = hubBotProviderStatus(cfg, row.id);
  const connected = st.tone === 'is-ok' || st.loggedIn === true;
  if (connected) return { connected: true, tone: 'is-ok', label: st.label || t('연결됨', 'Connected'), hint: row.desc };
  if (st.installed === true || st.tone === 'is-warn') return { connected: false, tone: 'is-warn', label: st.label || t('설치됨', 'Installed'), hint: row.desc };
  if (hubBotActiveProviderId(cfg) === row.id) return { connected: true, tone: 'is-ok', label: t('연결됨', 'Connected'), hint: row.desc };
  return { connected: false, tone: 'is-off', label: st.label || t('미연결', 'Not connected'), hint: row.desc };
 }
 if (hubBotActiveProviderId(cfg) === row.id) {
  const model = text(cfg && cfg.model).trim();
  return { connected: true, tone: 'is-ok', label: t('연결됨', 'Connected'), hint: model || row.desc };
 }
 return { connected: false, tone: 'is-off', label: t('미연결', 'Not connected'), hint: row.desc };
}

function hubBotEnsureProviderMasterShell() {
 const panel = $('hubbotPanelSub');
 if (!panel) return null;
 let shell = $('hubbotProviderMasterShell');
 if (shell) return shell;
 shell = el('section', 'hubbot-prov-master');
 shell.id = 'hubbotProviderMasterShell';
 shell.setAttribute('aria-label', t('AI 두뇌 제공자 선택', 'AI brain provider picker'));
 const def = el('div', 'hubbot-prov-default');
 def.id = 'hubbotProviderDefaultCard';
 const defIco = el('span', 'hubbot-prov-ico');
 defIco.id = 'hubbotProviderDefaultIcon';
 const defMain = el('span', 'hubbot-prov-default-main');
 const defTitle = el('strong', 'hubbot-prov-default-title');
 defTitle.id = 'hubbotProviderDefaultTitle';
 const defSub = el('span', 'hubbot-prov-default-sub');
 defSub.id = 'hubbotProviderDefaultSub';
 defMain.append(defTitle, defSub);
 def.append(defIco, defMain);

 const head1 = el('div', 'hubbot-prov-section-head');
 const lbl1 = el('span', 'hubbot-prov-section-title', t('연결됨', 'Connected'));
 lbl1.id = 'hubbotProviderConnectedLabel';
 const search = document.createElement('input');
 search.id = 'hubbotProviderSearch';
 search.type = 'search';
 search.className = 'hubbot-prov-search';
 search.placeholder = t('제공자 검색', 'Search providers');
 search.setAttribute('aria-label', t('제공자 검색', 'Search providers'));
 search.setAttribute('autocomplete', 'off');
 search.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
   event.preventDefault();
   event.stopPropagation();
  }
 });
 search.addEventListener('input', () => applyHubBotProviderSearchFilter());
 search.addEventListener('search', () => applyHubBotProviderSearchFilter());
 head1.append(lbl1, search);
 const connGroup = el('div', 'hubbot-prov-group');
 connGroup.id = 'hubbotProviderConnectedGroup';
 connGroup.setAttribute('role', 'group');
 connGroup.setAttribute('aria-labelledby', 'hubbotProviderConnectedLabel');
 connGroup.hidden = true;
 const connEmpty = el('p', 'hubbot-prov-empty', t('아직 연결된 제공자가 없습니다.', 'No connected providers yet.'));
 connEmpty.id = 'hubbotProviderConnectedEmpty';
 connEmpty.hidden = true;
 const sec1 = el('div', 'hubbot-prov-section');
 sec1.append(head1, connGroup, connEmpty);

 const head2 = el('div', 'hubbot-prov-section-head');
 const lbl2 = el('span', 'hubbot-prov-section-title', t('다른 제공자', 'Other providers'));
 lbl2.id = 'hubbotProviderOtherLabel';
 head2.append(lbl2);
 const otherGroup = el('div', 'hubbot-prov-group');
 otherGroup.id = 'hubbotProviderOtherGroup';
 otherGroup.setAttribute('role', 'group');
 otherGroup.setAttribute('aria-labelledby', 'hubbotProviderOtherLabel');
 const otherEmpty = el('p', 'hubbot-prov-empty', t('조건에 맞는 제공자가 없습니다.', 'No matching providers.'));
 otherEmpty.id = 'hubbotProviderOtherEmpty';
 otherEmpty.hidden = true;
 const sec2 = el('div', 'hubbot-prov-section');
 sec2.append(head2, otherGroup, otherEmpty);

 const searchEmpty = el('p', 'hubbot-prov-empty', t('검색 결과가 없습니다.', 'No matching providers.'));
 searchEmpty.id = 'hubbotProviderSearchEmpty';
 searchEmpty.hidden = true;
 shell.append(def, sec1, sec2, searchEmpty);
 const intro = $('hubbotSubIntro');
 if (intro && intro.parentElement === panel) panel.insertBefore(shell, intro);
 else panel.insertBefore(shell, panel.firstChild);
 return shell;
}

function hubBotEnsureProviderDetailHeads() {
 for (const panelId of ['hubbotPanelSub', 'hubbotPanelKey']) {
  const panel = $(panelId);
  if (!panel) continue;
  const headId = panelId === 'hubbotPanelSub' ? 'hubbotProvDetailHeadSub' : 'hubbotProvDetailHeadKey';
  if ($(headId)) continue;
  const head = el('div', 'hubbot-prov-detail-head');
  head.id = headId;
  head.hidden = true;
  const top = el('div', 'hubbot-prov-detail-top');
  const back = el('button', 'hubbot-prov-back');
  back.type = 'button';
  back.textContent = t('← 제공자', '← Providers');
  back.setAttribute('aria-label', t('제공자 목록으로 돌아가기', 'Back to provider list'));
  back.addEventListener('click', () => hubBotProviderBack());
  const ico = el('span', 'hubbot-prov-ico');
  ico.setAttribute('aria-hidden', 'true');
  const title = el('strong', 'hubbot-prov-detail-title');
  const pill = el('span', 'hubbot-prov-row-pill');
  top.append(back, ico, title, pill);
  const statusEl = el('p', 'hubbot-prov-detail-status');
  statusEl.hidden = true;
  statusEl.setAttribute('role', 'status');
  statusEl.setAttribute('aria-live', 'polite');
  head.append(top, statusEl);
  panel.insertBefore(head, panel.firstChild);
 }
}

function hubBotProviderRowButton(row, state) {
 const btn = el('button', 'hubbot-prov-row');
 btn.type = 'button';
 btn.dataset.providerId = row.id;
 btn.dataset.providerKind = row.kind;
 btn.dataset.providerSearch = [row.id, row.title, row.desc, state.label, state.hint].join(' ').toLowerCase();
 const ico = el('span', 'hubbot-prov-ico');
 ico.setAttribute('aria-hidden', 'true');
 ico.append(hubBotProviderIconSvg(row.id));
 const main = el('span', 'hubbot-prov-row-main');
 const title = el('span', 'hubbot-prov-row-title', row.title);
 const sub = el('span', 'hubbot-prov-row-sub', state.hint || row.desc);
 main.append(title, sub);
 const pill = el('span', 'hubbot-prov-row-pill ' + state.tone, state.label);
 const chev = el('span', 'hubbot-prov-row-chev', '›');
 chev.setAttribute('aria-hidden', 'true');
 btn.append(ico, main, pill, chev);
 btn.addEventListener('click', () => hubBotEnterProviderDetail(row.kind, row.id));
 return btn;
}

function applyHubBotProviderSearchFilter() {
 const shell = $('hubbotProviderMasterShell');
 if (!shell) return;
 const input = $('hubbotProviderSearch');
 const query = text(input && input.value).trim().toLowerCase();
 let total = 0;
 for (const gid of ['hubbotProviderConnectedGroup', 'hubbotProviderOtherGroup']) {
  const group = $(gid);
  if (!group) continue;
  let visible = 0;
  for (const rowEl of group.querySelectorAll('.hubbot-prov-row')) {
   const match = !query || (rowEl.dataset.providerSearch || '').includes(query);
   rowEl.hidden = !match;
   if (match) visible += 1;
  }
  group.hidden = visible === 0;
  const empty = $(gid === 'hubbotProviderConnectedGroup' ? 'hubbotProviderConnectedEmpty' : 'hubbotProviderOtherEmpty');
  if (empty) empty.hidden = !(visible === 0 && !query);
  total += visible;
 }
 const searchEmpty = $('hubbotProviderSearchEmpty');
 if (searchEmpty) searchEmpty.hidden = !(query && total === 0);
}

function renderHubBotProviderMaster(cfg, connMap, rows) {
 const shell = hubBotEnsureProviderMasterShell();
 if (!shell) return;
 const activeId = hubBotActiveProviderId(cfg);
 const activeRow = rows.find(row => row.id === activeId) || {
  id: activeId || 'none',
  kind: 'none',
  title: activeId && activeId !== 'none' ? activeId : t('기본 모드', 'Basic mode'),
  desc: '',
 };
 const defIco = $('hubbotProviderDefaultIcon');
 if (defIco) defIco.replaceChildren(hubBotProviderIconSvg(activeRow.kind === 'none' ? '' : activeRow.id));
 const defTitle = $('hubbotProviderDefaultTitle');
 if (defTitle) defTitle.textContent = activeRow.title || activeRow.id;
 const defSub = $('hubbotProviderDefaultSub');
 if (defSub) {
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  defSub.textContent = hubBotSettingsSummaryText(cfg, hb);
 }
 const decorated = rows.map(row => ({ row, state: hubBotProviderRowState(cfg, row, connMap) }));
 const connectedRows = decorated.filter(item => item.state.connected);
 const otherRows = decorated.filter(item => !item.state.connected);
 const connEntries = Array.from(connMap.entries()).map(([id, rec]) => [id, rec.connected, rec.connection_status, rec.connection_hint]);
 const sig = JSON.stringify([
  text(cfg && cfg.provider), text(cfg && cfg.auth_type), text(cfg && cfg.model), text(cfg && cfg.base_url),
  cfg && cfg.has_api_key === true, cfg && cfg.has_oauth_token === true,
  cfg && cfg.has_firecrawl_api_key === true, cfg && cfg.has_tavily_api_key === true,
  text(cfg && cfg.firecrawl_api_key_hint), text(cfg && cfg.tavily_api_key_hint), text(cfg && cfg.web_search_provider),
  connEntries,
  decorated.map(item => [item.row.id, item.row.kind, item.row.title, item.row.desc, item.state.connected, item.state.tone, item.state.label, item.state.hint]),
 ]);
 if (sig !== hubBotProviderMasterSig) {
  const connGroup = $('hubbotProviderConnectedGroup');
  if (connGroup) connGroup.replaceChildren(...connectedRows.map(item => hubBotProviderRowButton(item.row, item.state)));
  const otherGroup = $('hubbotProviderOtherGroup');
  if (otherGroup) otherGroup.replaceChildren(...otherRows.map(item => hubBotProviderRowButton(item.row, item.state)));
  hubBotProviderMasterSig = sig;
 }
 applyHubBotProviderSearchFilter();
}

function renderHubBotSubCardsImpl() {
 const host = $('hubbotSubCards');
 if (!host) return;
 const sig = HUBBOT_AUTH_PROVIDERS.map(p => {
  const status = hubBotProviderStatus(hubBotConfigCache, p.id);
  return [p.id, status.label, status.tone, status.loggedIn === true ? 1 : 0, p.preset ? 1 : 0].join('|');
 }).join(';') + '|' + text(typeof lang !== 'undefined' ? lang : '');
 if (sig === hubBotProviderSubCardsSig && host.children.length) return;
 hubBotProviderSubCardsSig = sig;
 host.replaceChildren();
 for (const p of HUBBOT_AUTH_PROVIDERS) {
  const card = el('div', 'hubbot-card');
  card.dataset.providerId = p.id;
  const head = el('div', 'hubbot-card-head');
  head.append(el('span', 'hubbot-card-title', t(p.titleKo, p.titleEn)));
  const status = hubBotProviderStatus(hubBotConfigCache, p.id);
  head.append(el('span', 'hubbot-card-state ' + status.tone, status.label));
  card.append(head, el('p', 'hubbot-card-note', t(p.descKo, p.descEn)));
  const btn = el('button', 'primary hubbot-sub-connect');
  btn.type = 'button';
  btn.dataset.provider = p.id;
  if (p.preset) {
   btn.setAttribute('aria-label', t(p.titleKo + ' 기본값 불러오기', 'Fill ' + p.titleEn + ' defaults'));
   btn.append(createKubaiIcon('key', { size: 'sm' }), el('span', 'kub-lbl', t('게이트웨이 설정 불러오기', 'Fill gateway defaults')));
   btn.addEventListener('click', () => applyHubBotProviderPreset(p.id));
  } else {
   btn.setAttribute('aria-label', t(p.titleKo + ' 구독 연결 시작', 'Start ' + p.titleEn + ' subscription auth'));
   btn.append(createKubaiIcon('key', { size: 'sm' }), el('span', 'kub-lbl', t('구독 연결 시작', 'Start subscription sign-in')));
   btn.addEventListener('click', () => { void startHubBotAuth(p.id); });
  }
  card.append(btn);
  host.append(card);
 }
}

function hubBotApplyProviderDetailVisibility() {
 const detail = hubBotProviderDetail;
 const subPanel = $('hubbotPanelSub');
 const keyPanel = $('hubbotPanelKey');
 const subDetail = Boolean(detail && detail.panel === 'hubbotPanelSub');
 const keyDetail = Boolean(detail && detail.panel === 'hubbotPanelKey');
 const webSearchDetail = Boolean(detail && detail.kind === 'websearch');
 if (subPanel) subPanel.classList.toggle('is-provider-detail', subDetail);
 if (keyPanel) {
  keyPanel.classList.toggle('is-provider-detail', keyDetail);
  keyPanel.classList.toggle('is-websearch-detail', webSearchDetail);
 }
 const master = $('hubbotProviderMasterShell');
 if (master) master.hidden = Boolean(detail);
 const subHead = $('hubbotProvDetailHeadSub');
 if (subHead) subHead.hidden = !subDetail;
 const keyHead = $('hubbotProvDetailHeadKey');
 if (keyHead) keyHead.hidden = !keyDetail;
 const intro = $('hubbotSubIntro');
 const cards = $('hubbotSubCards');
 const oauthCard = $('hubbotOauthCard');
 const authCard = $('hubbotAuthCard');
 const keyIntro = $('hubbotKeyIntro');
 const opencodeCard = $('hubbotOpenCodeCard');
 const webSearch = $('hubbotWebSearchSection');
 const directGrid = keyPanel ? Array.from(keyPanel.children).find(child => child.classList && child.classList.contains('hubbot-field-grid')) || null : null;
 const flow = typeof hubBotAuthFlow !== 'undefined' && hubBotAuthFlow && typeof hubBotAuthFlow === 'object' ? hubBotAuthFlow : null;
 const flowProvider = flow ? text(flow.provider).trim() : '';
 const flowMatches = Boolean(detail && flowProvider && flowProvider === text(detail.providerId).trim());
 if (!detail) {
  if (intro) intro.hidden = true;
  if (cards) cards.hidden = true;
  if (oauthCard) oauthCard.hidden = true;
  if (authCard) authCard.hidden = true;
  if (keyIntro) keyIntro.hidden = false;
  if (webSearch) webSearch.hidden = false;
  if (directGrid) directGrid.hidden = false;
  if (typeof hubBotSyncFooterMode === 'function') hubBotSyncFooterMode();
  return;
 }
 if (detail.panel === 'hubbotPanelSub') {
  if (cards) {
   let any = false;
   for (const card of cards.querySelectorAll('.hubbot-card')) {
    const show = detail.kind === 'sub'
     ? card.dataset.providerId === detail.providerId
     : (detail.providerId === HUBBOT_PROVIDER_OCX_ID && card.dataset.providerId === HUBBOT_PROVIDER_OCX_ID);
    card.hidden = !show;
    if (show) any = true;
   }
   cards.hidden = !any;
  }
  if (intro) intro.hidden = true;
  if (oauthCard) oauthCard.hidden = detail.kind === 'sub';
  if (authCard) authCard.hidden = !flowMatches;
  if (keyIntro) keyIntro.hidden = false;
  if (webSearch) webSearch.hidden = false;
  if (opencodeCard) opencodeCard.hidden = true;
  if (directGrid) directGrid.hidden = false;
  if (typeof hubBotSyncFooterMode === 'function') hubBotSyncFooterMode();
  return;
 }
 if (cards) cards.hidden = true;
 if (oauthCard) oauthCard.hidden = true;
 if (authCard) authCard.hidden = true;
 if (keyIntro) keyIntro.hidden = true;
 if (detail.kind === 'websearch') {
  if (webSearch) webSearch.hidden = false;
  if (opencodeCard) opencodeCard.hidden = true;
  if (directGrid) directGrid.hidden = true;
 } else {
  if (webSearch) webSearch.hidden = true;
  if (opencodeCard) opencodeCard.hidden = detail.providerId !== 'opencode';
  if (directGrid) directGrid.hidden = false;
 }
 if (typeof hubBotSyncFooterMode === 'function') hubBotSyncFooterMode();
}

function hubBotUpdateDetailHead(head, row, state) {
 if (!head) return;
 const ico = head.querySelector('.hubbot-prov-ico');
 if (ico) {
  ico.replaceChildren(hubBotProviderIconSvg(row.kind === 'none' ? '' : row.id));
  ico.setAttribute('aria-hidden', 'true');
 }
 const title = head.querySelector('.hubbot-prov-detail-title');
 if (title) title.textContent = row.title || row.id;
 const pill = head.querySelector('.hubbot-prov-row-pill');
 if (pill) {
  pill.className = 'hubbot-prov-row-pill ' + state.tone;
  pill.textContent = state.label;
 }
 const back = head.querySelector('.hubbot-prov-back');
 if (back) back.textContent = t('← 제공자', '← Providers');
}

function syncHubBotProviderDetailHead(cfg, connMap, rows) {
 const detail = hubBotProviderDetail;
 if (!detail) return;
 const row = rows.find(item => item.id === detail.providerId) || {
  id: detail.providerId,
  kind: detail.kind,
  title: detail.providerId,
  desc: '',
 };
 const state = hubBotProviderRowState(cfg, row, connMap);
 const head = $(detail.panel === 'hubbotPanelSub' ? 'hubbotProvDetailHeadSub' : 'hubbotProvDetailHeadKey');
 hubBotUpdateDetailHead(head, row, state);
}

function syncHubBotProviderDetailStatus() {
 const detail = hubBotProviderDetail;
 const heads = [$('hubbotProvDetailHeadSub'), $('hubbotProvDetailHeadKey')];
 const active = detail ? (detail.panel === 'hubbotPanelSub' ? heads[0] : heads[1]) : null;
 const settings = $('hubbotSettingsStatus');
 const auth = $('hubbotAuthStatus');
 const flow = typeof hubBotAuthFlow !== 'undefined' && hubBotAuthFlow && typeof hubBotAuthFlow === 'object' ? hubBotAuthFlow : null;
 const flowProvider = flow ? text(flow.provider).trim() : '';
 const flowMatches = Boolean(detail && flowProvider && flowProvider === text(detail.providerId).trim());
 const candidates = [];
 if (settings && !settings.hidden && text(settings.textContent).trim()) {
  candidates.push({ msg: text(settings.textContent).trim(), isError: settings.classList.contains('error') });
 }
 if (auth && flowMatches && !auth.hidden && text(auth.textContent).trim()) {
  candidates.push({ msg: text(auth.textContent).trim(), isError: auth.classList.contains('error') });
 }
 const chosen = candidates.find(item => item.isError) || candidates[0] || null;
 for (const head of heads) {
  if (!head) continue;
  const node = head.querySelector('.hubbot-prov-detail-status');
  if (!node) continue;
  if (!active || head !== active || !chosen) {
   node.hidden = true;
   node.textContent = '';
   node.classList.remove('is-error', 'is-success');
   continue;
  }
  node.textContent = chosen.msg;
  node.hidden = false;
  node.classList.toggle('is-error', chosen.isError);
  node.classList.toggle('is-success', !chosen.isError);
 }
}

function hubBotApplyVisibilitySoft() {
 hubBotEnsureProviderDetailHeads();
 hubBotApplyProviderDetailVisibility();
 syncHubBotProviderDetailStatus();
}

function hubBotSubscriptionProviderConnected(providerId) {
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 const rows = hubBotProviderRows(cfg);
 const row = rows.find(item => item.id === providerId);
 if (!row) return hubBotActiveProviderId(cfg) === providerId;
 return hubBotProviderRowState(cfg, row, hubBotProviderConnections(cfg)).connected === true;
}

function hubBotSetFooterButton(id, visible) {
 const btn = $(id);
 if (btn) btn.hidden = !visible;
}

function hubBotSyncFooterMode() {
 const dlg = $('hubbotSettingsDialog');
 if (!dlg) return 'other';
 const detail = hubBotProviderDetail;
 const subPanel = $('hubbotPanelSub');
 const keyPanel = $('hubbotPanelKey');
 let mode = 'other';
 if (subPanel && !subPanel.hidden) {
  if (detail && detail.panel === 'hubbotPanelSub' && subPanel.classList.contains('is-provider-detail')) {
   mode = detail.kind === 'sub' ? 'detail-sub' : 'detail-edit';
  } else {
   mode = 'master';
  }
 } else if (keyPanel && !keyPanel.hidden) {
  if (detail && detail.kind === 'websearch') mode = 'detail-websearch';
  else if (detail && detail.panel === 'hubbotPanelKey') mode = 'detail-edit';
  else mode = 'master';
 } else {
  const selected = HUBBOT_TAB_IDS.find(id => $(id) && $(id).getAttribute('aria-selected') === 'true') || '';
  mode = selected === 'hubbotTabOps' ? 'ops' : 'other';
 }
 dlg.dataset.footerMode = mode;
 const subConnected = mode === 'detail-sub' && hubBotSubscriptionProviderConnected(detail && detail.providerId);
 const showTest = mode === 'ops' || mode === 'detail-edit' || (mode === 'detail-sub' && subConnected);
 const showReset = mode === 'ops' || (mode === 'detail-sub' && subConnected);
 const showSave = mode === 'ops' || mode === 'detail-edit' || mode === 'detail-websearch';
 const showAll = mode === 'other';
 hubBotSetFooterButton('hubbotTestBtn', showAll || showTest);
 hubBotSetFooterButton('hubbotResetBtn', showAll || showReset);
 hubBotSetFooterButton('hubbotSaveBtn', showAll || showSave);
 hubBotSetFooterButton('hubbotCloseBtn', true);
 return mode;
}

function hubBotShowPanel(tabId) {
 const target = HUBBOT_TAB_IDS.includes(tabId) ? tabId : HUBBOT_TAB_IDS[0];
 const visualTab = target === 'hubbotTabKey' ? 'hubbotTabSub' : target;
 const idx = HUBBOT_TAB_IDS.indexOf(target);
 for (const id of HUBBOT_TAB_IDS) {
  const tab = $(id);
  if (!tab) continue;
  const selected = id === visualTab;
  tab.setAttribute('aria-selected', String(selected));
  tab.tabIndex = selected ? 0 : -1;
  tab.classList.toggle('is-active', selected);
 }
 for (const id of HUBBOT_PANEL_IDS) {
  const panel = $(id);
  if (panel) panel.hidden = id !== HUBBOT_PANEL_IDS[idx];
 }
 if (typeof hubBotSyncFooterMode === 'function') hubBotSyncFooterMode();
}

function hubBotTakeProviderFormSnapshot() {
 const val = id => $('' + id) ? $('' + id).value : '';
 const selectedTab = HUBBOT_TAB_IDS.find(id => $(id) && $(id).getAttribute('aria-selected') === 'true') || 'hubbotTabSub';
 return {
  apiProvider: val('hubbotApiProvider'),
  apiBaseUrl: val('hubbotApiBaseUrl'),
  apiModel: val('hubbotApiModel'),
  apiKey: val('hubbotApiKey'),
  apiKeyClear: Boolean($('hubbotApiKeyClear') && $('hubbotApiKeyClear').checked),
  oauthBaseUrl: val('hubbotOauthBaseUrl'),
  oauthModel: val('hubbotOauthModel'),
  oauthToken: val('hubbotOauthToken'),
  oauthRefreshUrl: val('hubbotOauthRefreshUrl'),
  oauthRefreshToken: val('hubbotOauthRefreshToken'),
  decisionProvider: val('hubbotDecisionProvider'),
  decisionModel: val('hubbotDecisionModel'),
  reasoningEffort: typeof hubBotReasoningEffort !== 'undefined' ? hubBotReasoningEffort : 'auto',
  activeTab: selectedTab,
  apiDirtyAt: hubBotApiDirtyAt,
  oauthDirtyAt: hubBotOauthDirtyAt,
 };
}

function hubBotRestoreProviderFormSnapshot(snapshot) {
 if (!snapshot) return;
 const setVal = (id, value) => {
  const node = $(id);
  if (node) node.value = text(value);
 };
 setVal('hubbotApiProvider', snapshot.apiProvider);
 if ($('hubbotApiProvider') && !Array.from($('hubbotApiProvider').options).some(opt => opt.value === snapshot.apiProvider)) {
  setVal('hubbotApiProvider', snapshot.apiProvider);
 }
 setVal('hubbotApiBaseUrl', snapshot.apiBaseUrl);
 setVal('hubbotApiModel', snapshot.apiModel);
 setVal('hubbotApiKey', snapshot.apiKey);
 if ($('hubbotApiKeyClear')) $('hubbotApiKeyClear').checked = Boolean(snapshot.apiKeyClear);
 setVal('hubbotOauthBaseUrl', snapshot.oauthBaseUrl);
 setVal('hubbotOauthModel', snapshot.oauthModel);
 setVal('hubbotOauthToken', snapshot.oauthToken);
 setVal('hubbotOauthRefreshUrl', snapshot.oauthRefreshUrl);
 setVal('hubbotOauthRefreshToken', snapshot.oauthRefreshToken);
 setVal('hubbotDecisionProvider', snapshot.decisionProvider);
 setVal('hubbotDecisionModel', snapshot.decisionModel);
 if (typeof hubBotReasoningEffort !== 'undefined') hubBotReasoningEffort = snapshot.reasoningEffort || 'auto';
 hubBotApiDirtyAt = Number(snapshot.apiDirtyAt) || 0;
 hubBotOauthDirtyAt = Number(snapshot.oauthDirtyAt) || 0;
 if (typeof renderHubBotReasoningGroup === 'function') renderHubBotReasoningGroup();
 if (typeof renderHubBotOpenCodeCard === 'function') renderHubBotOpenCodeCard();
}

function hubBotProviderSaveIntent() {
 const detail = hubBotProviderDetail;
 if (detail && detail.kind === 'websearch') return 'preserve';
 if (detail) {
  if (detail.panel === 'hubbotPanelKey') return 'api';
  if (detail.kind === 'oauth') {
   const fields = ['hubbotOauthToken', 'hubbotOauthBaseUrl', 'hubbotOauthRefreshUrl', 'hubbotOauthRefreshToken']
    .map(id => text($(id) && $(id).value).trim());
   return fields.every(value => !value) ? 'preserve' : 'oauth';
  }
 }
 const apiDirty = hubBotApiDirtyAt > 0;
 const oauthDirty = hubBotOauthDirtyAt > 0;
 if (apiDirty && !oauthDirty) return 'api';
 if (oauthDirty && !apiDirty) return 'oauth';
 if (apiDirty && oauthDirty) return hubBotApiDirtyAt >= hubBotOauthDirtyAt ? 'api' : 'oauth';
 return 'preserve';
}

function hubBotEnsureApiProviderOption(providerId) {
 const sel = $('hubbotApiProvider');
 if (!sel) return null;
 if (providerId && !Array.from(sel.options).some(opt => opt.value === providerId)) {
  const opt = document.createElement('option');
  opt.value = providerId;
  opt.textContent = providerId;
  sel.appendChild(opt);
 }
 return sel;
}

function hubBotClearApiKeyInputs() {
 if ($('hubbotApiKey')) $('hubbotApiKey').value = '';
 if ($('hubbotApiKeyClear')) $('hubbotApiKeyClear').checked = false;
}

function hubBotBrowseSnapshotFromConfig(cfg, activeTab) {
 const src = hubBotPlainObject(cfg) || {};
 const provider = text(src.provider).trim();
 const oauthBound = src.auth_type === 'oauth_bearer' || src.auth_type === 'subscription' || provider === 'oauth-bearer';
 const sel = $('hubbotApiProvider');
 const decisionSel = $('hubbotDecisionProvider');
 const decisionModel = $('hubbotDecisionModel');
 return {
  apiProvider: provider || (sel ? sel.value : ''),
  apiBaseUrl: text(src.base_url),
  apiModel: text(src.model),
  apiKey: '',
  apiKeyClear: false,
  oauthBaseUrl: text(src.oauth_base_url || (oauthBound ? src.base_url : '')),
  oauthModel: text(src.oauth_model || (oauthBound ? src.model : '')),
  oauthToken: '',
  oauthRefreshUrl: text(src.oauth_refresh_url),
  oauthRefreshToken: '',
  decisionProvider: decisionSel ? decisionSel.value : text(src.decision_provider),
  decisionModel: decisionModel ? decisionModel.value : text(src.decision_model),
  reasoningEffort: typeof hubBotReasoningEffort !== 'undefined' ? hubBotReasoningEffort : 'auto',
  activeTab: activeTab || 'hubbotTabSub',
  apiDirtyAt: 0,
  oauthDirtyAt: 0,
 };
}

function hubBotReapplyProviderDetailAfterSync(browseTab) {
 const detail = hubBotProviderDetail;
 if (!detail) return;
 if (detail.kind === 'websearch') return;
 if (detail.kind !== 'api' && detail.panel !== 'hubbotPanelKey') return;
 const savedCfg = hubBotPlainObject(hubBotConfigCache) || {};
 hubBotProviderDetailSnapshot = hubBotBrowseSnapshotFromConfig(savedCfg, browseTab);
 const detailProviderId = text(detail.providerId).trim();
 if (!detailProviderId) return;
 const sel = hubBotEnsureApiProviderOption(detailProviderId);
 if (sel) sel.value = detailProviderId;
 const sameSaved = detailProviderId === text(savedCfg.provider).trim() && text(savedCfg.auth_type).trim() === 'api_key';
 if (sameSaved) {
  if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = text(savedCfg.base_url || '');
  if ($('hubbotApiModel')) $('hubbotApiModel').value = text(savedCfg.model || '');
 } else if (typeof applyHubBotProviderDefaults === 'function') {
  applyHubBotProviderDefaults();
 }
 hubBotClearApiKeyInputs();
 if (typeof renderHubBotReasoningGroup === 'function') renderHubBotReasoningGroup();
 if (typeof renderHubBotOpenCodeCard === 'function') renderHubBotOpenCodeCard();
}

function hubBotDiscardProviderDraft() {
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 const provider = text(cfg.provider).trim();
 const oauthBound = cfg.auth_type === 'oauth_bearer' || cfg.auth_type === 'subscription' || provider === 'oauth-bearer';
 const providerSel = $('hubbotApiProvider');
 if (providerSel) {
  if (provider && Array.from(providerSel.options).some(opt => opt.value === provider)) providerSel.value = provider;
  else if (provider) providerSel.value = provider;
 }
 if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = text(cfg.base_url);
 if ($('hubbotApiModel')) $('hubbotApiModel').value = text(cfg.model);
 if ($('hubbotApiKey')) $('hubbotApiKey').value = '';
 if ($('hubbotApiKeyClear')) $('hubbotApiKeyClear').checked = false;
 if ($('hubbotOauthBaseUrl')) $('hubbotOauthBaseUrl').value = text(cfg.oauth_base_url || (oauthBound ? cfg.base_url : ''));
 if ($('hubbotOauthModel')) $('hubbotOauthModel').value = text(cfg.oauth_model || (oauthBound ? cfg.model : ''));
 if ($('hubbotOauthToken')) $('hubbotOauthToken').value = '';
 if ($('hubbotOauthRefreshUrl')) $('hubbotOauthRefreshUrl').value = text(cfg.oauth_refresh_url);
 if ($('hubbotOauthRefreshToken')) $('hubbotOauthRefreshToken').value = '';
 hubBotApiDirtyAt = 0;
 hubBotOauthDirtyAt = 0;
 if (typeof syncHubBotWebSearchUi === 'function') syncHubBotWebSearchUi(cfg);
 if (typeof renderHubBotReasoningGroup === 'function') renderHubBotReasoningGroup();
 if (typeof renderHubBotOpenCodeCard === 'function') renderHubBotOpenCodeCard();
}

function hubBotEnterProviderDetail(kind, providerId) {
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 hubBotProviderDetailSnapshot = hubBotTakeProviderFormSnapshot();
 hubBotProviderLastFocusId = providerId;
 const panelId = kind === 'api' || kind === 'websearch' ? 'hubbotPanelKey' : 'hubbotPanelSub';
 hubBotProviderDetail = {
  kind,
  providerId,
  panel: panelId,
 };
 if (kind === 'api') {
  const sameSaved = text(cfg.provider).trim() === providerId && text(cfg.auth_type).trim() === 'api_key';
  const sel = hubBotEnsureApiProviderOption(providerId);
  if (sel) sel.value = providerId;
  if (sameSaved) {
   if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = text(cfg.base_url || '');
   if ($('hubbotApiModel')) $('hubbotApiModel').value = text(cfg.model || '');
   hubBotClearApiKeyInputs();
  } else {
   const def = hubBotProviderDefaultsFor(cfg, providerId) || { baseUrl: '', model: '' };
   if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = text(def.baseUrl);
   if ($('hubbotApiModel')) $('hubbotApiModel').value = text(def.model);
   hubBotClearApiKeyInputs();
  }
  hubBotShowPanel('hubbotTabKey');
  if (typeof renderHubBotReasoningGroup === 'function') renderHubBotReasoningGroup();
 } else if (kind === 'websearch') {
  // Web search reuses #hubbotPanelKey's section without touching the saved
  // LLM API provider selection; the CSS/visibility helpers swap the grids.
  hubBotShowPanel('hubbotTabKey');
 } else {
  hubBotShowPanel('hubbotTabSub');
 }
 if (typeof renderHubBotOpenCodeCard === 'function') renderHubBotOpenCodeCard();
 renderHubBotProviderUi();
 const dlg = $('hubbotSettingsDialog');
 if (dlg) dlg.scrollTop = 0;
 const panel = $(panelId);
 if (panel) panel.scrollTop = 0;
 const head = $(panelId === 'hubbotPanelSub' ? 'hubbotProvDetailHeadSub' : 'hubbotProvDetailHeadKey');
 const back = head && head.querySelector('.hubbot-prov-back');
 if (back && typeof back.focus === 'function') back.focus({ preventScroll: true });
}

function hubBotResetProviderDetail(opts = {}) {
 const snapshot = hubBotProviderDetailSnapshot;
 const restore = opts.restoreSnapshot === true;
 if (restore) {
  if (snapshot) hubBotRestoreProviderFormSnapshot(snapshot);
  else hubBotDiscardProviderDraft();
 }
 hubBotProviderDetail = null;
 hubBotProviderDetailSnapshot = null;
 if (opts.restoreTab) hubBotShowPanel(snapshot && snapshot.activeTab ? snapshot.activeTab : 'hubbotTabSub');
 if (typeof renderHubBotOpenCodeCard === 'function') renderHubBotOpenCodeCard();
 renderHubBotProviderUi();
 if (opts.focusRow && hubBotProviderLastFocusId) {
  const shell = $('hubbotProviderMasterShell');
  if (shell) {
   const rows = shell.querySelectorAll('.hubbot-prov-row');
   let target = null;
   for (const row of rows) {
    if (row.dataset.providerId === hubBotProviderLastFocusId) { target = row; break; }
   }
   if (target && typeof target.focus === 'function') target.focus({ preventScroll: true });
  }
 }
}

function hubBotProviderBack() {
 hubBotDiscardProviderDraft();
 hubBotProviderDetail = null;
 hubBotProviderDetailSnapshot = null;
 hubBotShowPanel('hubbotTabSub');
 if (typeof renderHubBotOpenCodeCard === 'function') renderHubBotOpenCodeCard();
 renderHubBotProviderUi();
 const dlg = $('hubbotSettingsDialog');
 if (dlg) dlg.scrollTop = 0;
 if (hubBotProviderLastFocusId) {
  const shell = $('hubbotProviderMasterShell');
  if (shell) {
   const rows = shell.querySelectorAll('.hubbot-prov-row');
   let target = null;
   for (const row of rows) {
    if (row.dataset.providerId === hubBotProviderLastFocusId) { target = row; break; }
   }
   if (target && typeof target.focus === 'function') target.focus({ preventScroll: true });
  }
 }
}

function hubBotHandleProviderTabSwitch() {
 hubBotDiscardProviderDraft();
 hubBotProviderDetail = null;
 hubBotProviderDetailSnapshot = null;
 renderHubBotProviderUi();
}

function hubBotOnProviderConfigSynced() {
 hubBotApiDirtyAt = 0;
 hubBotOauthDirtyAt = 0;
 const prev = hubBotProviderDetailSnapshot;
 hubBotResyncBrowseTab = prev && prev.activeTab ? prev.activeTab : 'hubbotTabSub';
 hubBotProviderDetailSnapshot = null;
 hubBotPendingProviderResync = true;
}

function hubBotOnProviderDialogClosed() {
 hubBotProviderDetail = null;
 hubBotProviderDetailSnapshot = null;
 hubBotApiDirtyAt = 0;
 hubBotOauthDirtyAt = 0;
 hubBotApplyVisibilitySoft();
 if ($('hubbotProviderMasterShell')) {
  const master = $('hubbotProviderMasterShell');
  if (master) master.hidden = false;
 }
}

function renderHubBotProviderUi() {
 hubBotEnsureProviderDetailHeads();
 for (const id of HUBBOT_TAB_IDS) {
  const tab = $(id);
  if (!tab) continue;
  tab.classList.toggle('is-active', tab.getAttribute('aria-selected') === 'true');
 }
 if (hubBotPendingProviderResync) {
  hubBotPendingProviderResync = false;
  const browseTab = hubBotResyncBrowseTab;
  hubBotResyncBrowseTab = 'hubbotTabSub';
  hubBotReapplyProviderDetailAfterSync(browseTab);
 }
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 const connMap = hubBotProviderConnections(cfg);
 const rows = hubBotProviderRows(cfg);
 renderHubBotSubCardsImpl();
 renderHubBotProviderMaster(cfg, connMap, rows);
 syncHubBotProviderDetailHead(cfg, connMap, rows);
 hubBotApplyProviderDetailVisibility();
 syncHubBotProviderDetailStatus();
}

function hubBotWireProviderUi() {
 if (hubBotProviderUiWired) return;
 hubBotProviderUiWired = true;
 for (const id of ['hubbotApiProvider', 'hubbotApiBaseUrl', 'hubbotApiModel', 'hubbotApiKey', 'hubbotApiKeyClear']) {
  const node = $(id);
  if (!node) continue;
  node.addEventListener('input', () => markHubBotApiDirty());
  node.addEventListener('change', () => markHubBotApiDirty());
 }
 for (const id of ['hubbotOauthBaseUrl', 'hubbotOauthModel', 'hubbotOauthToken', 'hubbotOauthRefreshUrl', 'hubbotOauthRefreshToken']) {
  const node = $(id);
  if (!node) continue;
  node.addEventListener('input', () => markHubBotOauthDirty());
  node.addEventListener('change', () => markHubBotOauthDirty());
 }
}

hubBotEnsureProviderMasterShell();
hubBotEnsureProviderDetailHeads();
hubBotWireProviderUi();
// --- HubBot provider list, icon set & master-detail settings UI (end) ---
