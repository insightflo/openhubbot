// Phase 2 Track 3: Secret Vault admin UI (in-memory admin session only).
// Never persists the Vault Admin session token in browser storage.
const VAULT_ADMIN_DEFAULT_TTL_MS = 30 * 60 * 1000;
const VAULT_TABS = ['entries', 'bot-keys', 'leases', 'audit'];
let vaultAdminSessionToken = null;
let vaultAdminSessionExpiresAt = 0;
let vaultStatusCache = null;
let vaultDialogMode = 'loading';
let vaultActiveTab = 'entries';
let vaultData = { entries: [], botKeys: [], leases: [], audit: [], loaded: false };
let vaultEditingEntryName = null;
let vaultUnlockDialogResolve = null;
let vaultUnlockDialogPromise = null;
let vaultUiWired = false;
let vaultBusy = false;

function vaultText(value) {
 return typeof text === 'function' ? text(value) : (value == null ? '' : String(value));
}

function vaultT(ko, en) {
 return typeof t === 'function' ? t(ko, en) : ko;
}

function vaultNode(tag, className, content) {
 if (typeof el === 'function') return el(tag, className, content);
 const node = document.createElement(tag);
 if (className) node.className = className;
 if (content != null) node.textContent = vaultText(content);
 return node;
}

function vaultEl(id) {
 return typeof $ === 'function' ? $(id) : document.getElementById(id);
}

function vaultApiBase() {
 try {
  if (typeof API_BASE !== 'undefined' && API_BASE) return API_BASE;
 } catch {}
 if (typeof location !== 'undefined' && location.pathname) {
  if (location.pathname.startsWith('/dashboard')) return '/dashboard/api';
  if (location.pathname.startsWith('/board')) return '/board/api';
 }
 return '/api';
}

function vaultRequestUrl(path) {
 const raw = vaultText(path);
 if (!raw.startsWith('/api/')) return raw;
 return vaultApiBase() + raw.slice(4);
}

async function vaultRequest(path, options = {}) {
 const headers = { ...(options.headers && typeof options.headers === 'object' ? options.headers : {}) };
 try {
  if (typeof token !== 'undefined' && token) headers.Authorization = 'Bearer ' + vaultText(token);
 } catch {}
 if (options.admin === true) {
  const adminToken = getVaultAdminToken();
  if (adminToken) headers['X-Vault-Admin-Token'] = adminToken;
 }
 const init = { method: options.method || 'GET', credentials: 'same-origin', cache: 'no-store', headers };
 if (options.body !== undefined) {
  if (typeof options.body === 'string') {
   init.body = options.body;
   headers['Content-Type'] = 'application/json';
  } else {
   init.body = JSON.stringify(options.body);
   headers['Content-Type'] = 'application/json';
  }
 }
 const response = await fetch(vaultRequestUrl(path), init);
 let body = null;
 try { body = await response.json(); } catch { body = null; }
 if (!response.ok) {
  const detail = body && typeof body === 'object' && (body.message || body.error) ? vaultText(body.message || body.error) : '';
  const error = new Error(detail || ('HTTP ' + response.status));
  error.status = response.status;
  error.body = body;
  throw error;
 }
 return body && typeof body === 'object' ? body : {};
}

function vaultParseExpiry(body) {
 const source = body && typeof body === 'object' ? body : {};
 const raw = source.expires_at != null ? source.expires_at
  : (source.vault_admin_session_expires_at != null ? source.vault_admin_session_expires_at
   : (source.admin_session_expires_at != null ? source.admin_session_expires_at
    : (source.session_expires_at != null ? source.session_expires_at : null)));
 let ms = 0;
 if (typeof raw === 'number' && Number.isFinite(raw)) ms = raw > 1e12 ? raw : raw * 1000;
 else if (typeof raw === 'string' && raw.trim()) {
  const trimmed = raw.trim();
  if (/^\d+(\.\d+)?$/.test(trimmed)) {
   const numeric = Number(trimmed);
   if (Number.isFinite(numeric)) ms = numeric > 1e12 ? numeric : numeric * 1000;
  } else {
   const parsed = Date.parse(trimmed);
   if (Number.isFinite(parsed)) ms = parsed;
  }
 }
 if (!ms) {
  const ttlRaw = source.expires_in != null ? source.expires_in
   : (source.ttl_seconds != null ? source.ttl_seconds : source.expires_in_seconds);
  const ttl = Number(ttlRaw);
  if (Number.isFinite(ttl) && ttl > 0) ms = Date.now() + ttl * 1000;
 }
 if (!ms) ms = Date.now() + VAULT_ADMIN_DEFAULT_TTL_MS;
 return ms;
}

function vaultExtractToken(body) {
 const source = body && typeof body === 'object' ? body : {};
 const raw = source.token != null ? source.token
  : (source.admin_token != null ? source.admin_token
   : (source.vault_admin_token != null ? source.vault_admin_token
    : (source.session_token != null ? source.session_token : source.vault_admin_session_token)));
 const value = vaultText(raw).trim();
 return value || '';
}

function getVaultAdminToken() {
 if (!vaultAdminSessionToken) return null;
 if (vaultAdminSessionExpiresAt && vaultAdminSessionExpiresAt <= Date.now()) {
  vaultAdminSessionToken = null;
  vaultAdminSessionExpiresAt = 0;
  return null;
 }
 return vaultAdminSessionToken;
}

function setVaultAdminSession(tokenValue, expiresAtValue) {
 const value = vaultText(tokenValue).trim();
 if (!value) return null;
 vaultAdminSessionToken = value;
 vaultAdminSessionExpiresAt = expiresAtValue || Date.now() + VAULT_ADMIN_DEFAULT_TTL_MS;
 return value;
}

function lockVaultAdminSession() {
 vaultAdminSessionToken = null;
 vaultAdminSessionExpiresAt = 0;
 vaultData = { entries: [], botKeys: [], leases: [], audit: [], loaded: false };
 vaultEditingEntryName = null;
 const dlg = vaultEl('secretVaultDialog');
 if (dlg && dlg.open && typeof refreshSecretVaultDialog === 'function') void refreshSecretVaultDialog();
}

function vaultSetUnlockError(errorNode, message) {
 if (!errorNode) return;
 const msg = vaultText(message).trim();
 errorNode.textContent = msg;
 errorNode.hidden = !msg;
}

function vaultUnlockErrorMessage(error) {
 const status = Number(error && error.status);
 if (status === 403) return vaultT('관리자 키가 올바르지 않습니다. 다시 확인해 주세요.', 'The admin key is not valid. Check it and try again.');
 if (status === 429) return vaultT('시도 횟수가 너무 많습니다. 잠시 후 다시 시도해 주세요.', 'Too many attempts. Wait a moment and try again.');
 const detail = error && error.message ? vaultText(error.message) : '';
 return vaultT('볼트 잠금 해제에 실패했습니다. 잠시 후 다시 시도해 주세요.', 'Could not unlock the vault. Try again shortly.')
  + (detail ? ' (' + detail + ')' : '');
}

async function vaultSubmitAdminKey(adminKey, errorNode) {
 const key = vaultText(adminKey).trim();
 if (!key) {
  vaultSetUnlockError(errorNode, vaultT('관리자 키를 입력해 주세요.', 'Enter the admin key.'));
  return null;
 }
 vaultSetUnlockError(errorNode, '');
 try {
  const result = await vaultRequest('/api/vault/unlock', { method: 'POST', body: { admin_key: key } });
  const tokenValue = vaultExtractToken(result);
  if (!tokenValue) {
   vaultSetUnlockError(errorNode, vaultT('볼트 잠금 해제 응답에 세션 토큰이 없습니다.', 'The vault unlock response did not include a session token.'));
   return null;
  }
  setVaultAdminSession(tokenValue, vaultParseExpiry(result));
  return tokenValue;
 } catch (error) {
  vaultSetUnlockError(errorNode, vaultUnlockErrorMessage(error));
  return null;
 }
}

function vaultResolveUnlock(tokenValue) {
 const resolve = vaultUnlockDialogResolve;
 vaultUnlockDialogResolve = null;
 vaultUnlockDialogPromise = null;
 const dlg = vaultEl('vaultUnlockDialog');
 if (dlg && dlg.open) {
  try { dlg.close(); } catch {}
 }
 if (resolve) resolve(tokenValue || null);
}

function ensureVaultAdminUnlocked() {
 const existing = getVaultAdminToken();
 if (existing) return Promise.resolve(existing);
 if (vaultUnlockDialogPromise) return vaultUnlockDialogPromise;
 const dlg = vaultEl('vaultUnlockDialog');
 if (!dlg) return Promise.resolve(null);
 const keyInput = vaultEl('vaultUnlockAdminKey');
 if (keyInput) keyInput.value = '';
 vaultSetUnlockError(vaultEl('vaultUnlockError'), '');
 vaultUnlockDialogPromise = new Promise(resolve => { vaultUnlockDialogResolve = resolve; });
 if (!dlg.open) {
  try { dlg.showModal(); } catch { dlg.open = true; }
 }
 if (keyInput && typeof keyInput.focus === 'function') keyInput.focus();
 return vaultUnlockDialogPromise;
}

function vaultListExtract(data, keys) {
 if (Array.isArray(data)) return { list: data, found: true };
 if (!data || typeof data !== 'object') return { list: [], found: false };
 for (const key of Array.isArray(keys) ? keys : [keys]) {
  if (Object.prototype.hasOwnProperty.call(data, key)) {
   const value = data[key];
   if (Array.isArray(value)) return { list: value, found: true };
   if (value && typeof value === 'object' && Array.isArray(value.items)) return { list: value.items, found: true };
  }
 }
 return { list: [], found: false };
}

function vaultStatusList(keys) {
 const status = vaultStatusCache && typeof vaultStatusCache === 'object' ? vaultStatusCache : null;
 if (!status) return { list: [], found: false };
 return vaultListExtract(status, keys);
}

async function vaultFetchCollection(path, keys, allowEmpty = true) {
 const fromStatus = vaultStatusList(keys);
 if (fromStatus.found) return fromStatus.list;
 try {
  const data = await vaultRequest(path, { admin: true });
  const parsed = vaultListExtract(data, keys);
  if (parsed.found) return parsed.list;
  const fallback = vaultStatusList(keys);
  if (fallback.found) return fallback.list;
  return allowEmpty ? [] : parsed.list;
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) throw error;
  const fallback = vaultStatusList(keys);
  if (fallback.found) return fallback.list;
  return allowEmpty ? [] : [];
 }
}

async function loadVaultData() {
 const [entries, botKeys, leases, audit] = await Promise.all([
  vaultFetchCollection('/api/vault/entries', ['entries', 'items', 'secrets']),
  vaultFetchCollection('/api/vault/bot-keys', ['bot_keys', 'keys', 'vault_keys']),
  vaultFetchCollection('/api/vault/leases', ['leases', 'items']),
  vaultFetchCollection('/api/vault/audit', ['audit', 'secret_vault_audit', 'entries', 'logs', 'items']),
 ]);
 vaultData = {
  entries: Array.isArray(entries) ? entries.filter(item => item && typeof item === 'object') : [],
  botKeys: Array.isArray(botKeys) ? botKeys.filter(item => item && typeof item === 'object') : [],
  leases: Array.isArray(leases) ? leases.filter(item => item && typeof item === 'object') : [],
  audit: Array.isArray(audit) ? audit.filter(item => item && typeof item === 'object') : [],
  loaded: true,
 };
}

function vaultSetMode(mode) {
 vaultDialogMode = mode;
 const setup = vaultEl('secretVaultSetup');
 const locked = vaultEl('secretVaultLocked');
 const body = vaultEl('secretVaultBody');
 const badge = vaultEl('secretVaultStateBadge');
 if (setup) setup.hidden = mode !== 'setup';
 if (locked) locked.hidden = mode !== 'locked';
 if (body) body.hidden = mode !== 'body';
 if (badge) {
  badge.hidden = mode === 'setup' || mode === 'loading' || mode === 'error';
  badge.textContent = mode === 'body' ? vaultT('잠금 해제됨', 'Unlocked') : (mode === 'locked' ? vaultT('잠김', 'Locked') : '');
 }
}

function vaultSetStatusMessage(message, kind = '') {
 const node = vaultEl('secretVaultStatus');
 if (!node) return;
 const msg = vaultText(message).trim();
 node.textContent = msg;
 node.hidden = !msg;
 node.classList.toggle('is-error', kind === 'error');
 node.classList.toggle('is-success', kind === 'success');
}

function vaultShowLockedWithError(message) {
 vaultSetMode('locked');
 if (message) {
  vaultSetStatusMessage(message, 'error');
 } else {
  vaultSetStatusMessage('');
 }
 const keyInput = vaultEl('vaultDialogAdminKey');
 if (keyInput && vaultEl('secretVaultDialog') && vaultEl('secretVaultDialog').open) keyInput.focus();
}

async function refreshSecretVaultDialog() {
 const dlg = vaultEl('secretVaultDialog');
 vaultSetMode('loading');
 vaultSetStatusMessage(vaultT('볼트 상태 확인 중…', 'Checking vault status…'));
 let status;
 try {
  status = await vaultRequest('/api/vault/status');
 } catch (error) {
  vaultStatusCache = null;
  vaultSetMode('locked');
  vaultSetStatusMessage(vaultT('볼트 상태를 확인하지 못했습니다.', 'Could not check vault status.') + (error && error.message ? ' (' + vaultText(error.message) + ')' : ''), 'error');
  return;
 }
 vaultStatusCache = status;
 if (status && status.configured === false) {
  vaultSetMode('setup');
  vaultSetStatusMessage('');
  return;
 }
 if (!getVaultAdminToken()) {
  vaultShowLockedWithError('');
  if (dlg && dlg.open) {
   const keyInput = vaultEl('vaultDialogAdminKey');
   if (keyInput && typeof keyInput.focus === 'function') keyInput.focus();
  }
  return;
 }
 try {
  await loadVaultData();
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) {
   vaultAdminSessionToken = null;
   vaultAdminSessionExpiresAt = 0;
   vaultShowLockedWithError(vaultT('관리자 세션이 만료되었습니다. 다시 잠금 해제해 주세요.', 'The admin session expired. Unlock again.'));
   return;
  }
  vaultSetStatusMessage(vaultT('볼트 데이터를 불러오지 못했습니다.', 'Could not load vault data.') + (error && error.message ? ' (' + vaultText(error.message) + ')' : ''), 'error');
  vaultSetMode('body');
  renderVaultPanels();
  return;
 }
 vaultSetMode('body');
 if (!vaultStatusMessageIsBusy()) vaultSetStatusMessage('');
 renderVaultPanels();
}

let vaultTransientMessage = '';
function vaultStatusMessageIsBusy() {
 return Boolean(vaultTransientMessage);
}

function vaultSetTransientStatus(message, kind = 'success') {
 vaultTransientMessage = vaultText(message).trim();
 vaultSetStatusMessage(vaultTransientMessage, kind);
 if (vaultTransientMessage) {
  setTimeout(() => {
   if (vaultTransientMessage !== message) return;
   vaultTransientMessage = '';
   if (vaultDialogMode === 'body') vaultSetStatusMessage('');
  }, 2600);
 }
}

function vaultNormalizeEntry(entry) {
 const raw = entry && typeof entry === 'object' ? entry : {};
 const name = vaultText(raw.name != null ? raw.name : (raw.entry_name != null ? raw.entry_name : raw.id)).trim();
 return {
  raw,
  id: vaultText(raw.id != null ? raw.id : (raw.entry_id != null ? raw.entry_id : raw.entryId)).trim(),
  name,
  label: vaultText(raw.label != null ? raw.label : name).trim() || name,
  kind: vaultText(raw.kind != null ? raw.kind : raw.type).trim(),
  serviceHint: vaultText(raw.service_hint != null ? raw.service_hint : raw.service).trim(),
  allowSubdomains: raw.allow_subdomains === true,
  injectHeader: vaultText(raw.inject_header).trim(),
  injectPrefix: vaultText(raw.inject_prefix),
  username: vaultText(raw.username).trim(),
  hint: vaultText(raw.hint != null ? raw.hint : raw.value_hint).trim(),
  allowedBots: Array.isArray(raw.allowed_bots) ? raw.allowed_bots.map(item => vaultText(item)).filter(Boolean) : [],
  allowProxy: raw.allow_proxy === true,
  allowLease: raw.allow_lease === true,
 };
}

function vaultMaskedHint(hint) {
 const value = vaultText(hint).trim();
 if (!value) return '••••••••';
 if (value.includes('•') || value.includes('*')) return value;
 return '••••••••' + value;
}

function vaultPeerBotIds() {
 const ids = [];
 try {
  if (typeof peers === 'function') {
   for (const peer of peers()) {
    if (!peer || typeof peer !== 'object') continue;
    if (typeof isHuman === 'function' && isHuman(peer)) continue;
    const id = vaultText(peer.id).trim();
    if (id && !ids.includes(id)) ids.push(id);
   }
  }
 } catch {}
 return ids;
}

function vaultAppendBotPills(container, allowedBots) {
 for (const botId of allowedBots) {
  container.append(vaultNode('span', 'sv-pill sv-pill-bot', botId));
 }
}

function renderVaultEntriesPanel() {
 const panel = vaultEl('vaultPanelEntries');
 if (!panel) return;
 panel.replaceChildren();
 const listWrap = vaultNode('div', 'sv-list sv-entries-list');
 if (!vaultData.entries.length) {
  listWrap.append(vaultNode('div', 'sv-empty', vaultT('아직 저장된 비밀값이 없습니다.', 'No secrets stored yet.')));
 }
 for (const entry of vaultData.entries) {
  const info = vaultNormalizeEntry(entry);
  if (!info.name) continue;
  const card = vaultNode('article', 'sv-card sv-entry-card');
  card.dataset.entryName = info.name;
  const head = vaultNode('div', 'sv-card-head');
  head.append(vaultNode('strong', 'sv-card-title', info.label));
  head.append(vaultNode('code', 'sv-card-name', info.name));
  if (info.kind) head.append(vaultNode('span', 'sv-badge sv-kind-badge', info.kind));
  card.append(head);
  if (info.serviceHint) {
   const serviceRow = vaultNode('div', 'sv-row sv-service-row');
   serviceRow.append(vaultNode('span', 'sv-row-label', vaultT('서비스', 'Service')));
   serviceRow.append(vaultNode('span', 'sv-row-value', info.serviceHint));
   if (info.allowSubdomains) serviceRow.append(vaultNode('span', 'sv-badge sv-subdomain-badge', vaultT('하위 도메인 허용', 'Subdomains allowed')));
   card.append(serviceRow);
  }
  if (info.injectHeader) {
   const headerRow = vaultNode('div', 'sv-row sv-inject-row');
   headerRow.append(vaultNode('span', 'sv-row-label', vaultT('주입 헤더', 'Inject header')));
   headerRow.append(vaultNode('code', 'sv-row-value', info.injectHeader + (info.injectPrefix ? ' ' + info.injectPrefix + '…' : '')));
   card.append(headerRow);
  }
  const hintRow = vaultNode('div', 'sv-row sv-hint-row');
  hintRow.append(vaultNode('span', 'sv-row-label', vaultT('값', 'Value')));
  hintRow.append(vaultNode('code', 'sv-hint', vaultMaskedHint(info.hint)));
  card.append(hintRow);
  if (info.allowedBots.length) {
   const botsRow = vaultNode('div', 'sv-row sv-bots-row');
   botsRow.append(vaultNode('span', 'sv-row-label', vaultT('허용 봇', 'Allowed bots')));
   const pills = vaultNode('div', 'sv-pills');
   vaultAppendBotPills(pills, info.allowedBots);
   botsRow.append(pills);
   card.append(botsRow);
  }
  if (info.allowProxy || info.allowLease) {
   const flags = vaultNode('div', 'sv-flags');
   if (info.allowProxy) flags.append(vaultNode('span', 'sv-badge sv-flag-proxy', vaultT('프록시', 'Proxy')));
   if (info.allowLease) flags.append(vaultNode('span', 'sv-badge sv-flag-lease', vaultT('임대', 'Lease')));
   card.append(flags);
  }
  const actions = vaultNode('div', 'sv-card-actions');
  const editBtn = vaultNode('button', 'sv-btn sv-entry-edit', vaultT('편집·교체', 'Edit / replace'));
  editBtn.type = 'button';
  editBtn.dataset.entryAction = 'edit';
  editBtn.addEventListener('click', () => {
   vaultEditingEntryName = info.name;
   refreshVaultEntriesForm();
   const form = vaultEl('vaultEntryForm');
   if (form && typeof form.scrollIntoView === 'function') form.scrollIntoView({ block: 'nearest' });
  });
  const deleteBtn = vaultNode('button', 'sv-btn danger sv-entry-delete', vaultT('삭제', 'Delete'));
  deleteBtn.type = 'button';
  deleteBtn.dataset.entryAction = 'delete';
  deleteBtn.addEventListener('click', () => { void deleteVaultEntry(info.id, info.name); });
  actions.append(editBtn, deleteBtn);
  card.append(actions);
  listWrap.append(card);
 }
 panel.append(listWrap);
 panel.append(renderVaultEntriesForm());
}

function vaultEditingEntry() {
 if (!vaultEditingEntryName) return null;
 const found = vaultData.entries.find(item => vaultNormalizeEntry(item).name === vaultEditingEntryName);
 return found ? vaultNormalizeEntry(found) : null;
}

function renderVaultEntriesForm() {
 const wrap = vaultNode('section', 'sv-form-card sv-entry-form-card');
 const editing = vaultEditingEntry();
 const heading = vaultNode('h3', 'sv-form-title', editing ? vaultT('비밀값 교체: ', 'Replace secret: ') + editing.name : '+ ' + vaultT('새 비밀값', 'New secret'));
 wrap.append(heading);
 const form = vaultNode('form', 'sv-form sv-entry-form');
 form.id = 'vaultEntryForm';
 form.autocomplete = 'off';
 const mkField = (labelText, input, hintText = '') => {
  const label = vaultNode('label', 'sv-field');
  label.append(vaultNode('span', 'sv-field-label', labelText));
  label.append(input);
  if (hintText) label.append(vaultNode('small', 'sv-field-hint', hintText));
  return label;
 };
 const nameInput = vaultNode('input', 'sv-input');
 nameInput.id = 'vaultEntryName';
 nameInput.type = 'text';
 nameInput.maxLength = 128;
 nameInput.placeholder = 'openai_api_key';
 if (editing) {
  nameInput.value = editing.name;
  nameInput.readOnly = true;
 }
 const labelInput = vaultNode('input', 'sv-input');
 labelInput.id = 'vaultEntryLabel';
 labelInput.type = 'text';
 labelInput.maxLength = 200;
 labelInput.placeholder = vaultT('예: OpenAI 운영 키', 'e.g. OpenAI production key');
 if (editing) labelInput.value = editing.label;
 const kindInput = vaultNode('input', 'sv-input');
 kindInput.id = 'vaultEntryKind';
 kindInput.type = 'text';
 kindInput.maxLength = 64;
 kindInput.placeholder = 'api_key, login, token, generic';
 if (editing) kindInput.value = editing.kind;
 const serviceInput = vaultNode('input', 'sv-input');
 serviceInput.id = 'vaultEntryServiceHint';
 serviceInput.type = 'text';
 serviceInput.maxLength = 255;
 serviceInput.placeholder = 'api.openai.com';
 if (editing) serviceInput.value = editing.serviceHint;
 const subLabel = vaultNode('label', 'sv-check');
 const subInput = vaultNode('input', 'sv-check-input');
 subInput.id = 'vaultEntryAllowSubdomains';
 subInput.type = 'checkbox';
 subInput.checked = Boolean(editing && editing.allowSubdomains);
 subLabel.append(subInput, vaultNode('span', '', vaultT('하위 도메인 허용', 'Allow subdomains')));
 const injectHeader = vaultNode('input', 'sv-input');
 injectHeader.id = 'vaultEntryInjectHeader';
 injectHeader.type = 'text';
 injectHeader.maxLength = 128;
 injectHeader.placeholder = 'Authorization';
 if (editing) injectHeader.value = editing.injectHeader;
 const injectPrefix = vaultNode('input', 'sv-input');
 injectPrefix.id = 'vaultEntryInjectPrefix';
 injectPrefix.type = 'text';
 injectPrefix.maxLength = 128;
 injectPrefix.placeholder = 'Bearer ';
 if (editing) injectPrefix.value = editing.injectPrefix;
 const usernameInput = vaultNode('input', 'sv-input');
 usernameInput.id = 'vaultEntryUsername';
 usernameInput.type = 'text';
 usernameInput.autocomplete = 'off';
 usernameInput.maxLength = 128;
 if (editing) usernameInput.value = editing.username;
 const valueInput = vaultNode('input', 'sv-input sv-secret-input');
 valueInput.id = 'vaultEntryValue';
 valueInput.type = 'password';
 valueInput.autocomplete = 'new-password';
 valueInput.placeholder = editing ? vaultT('비워 두면 기존 값을 유지합니다', 'Leave blank to keep the current value') : vaultT('비밀값을 입력하세요', 'Enter the secret value');
 const pemToggleLabel = vaultNode('label', 'sv-check sv-pem-toggle-row');
 const pemToggle = vaultNode('input', 'sv-check-input sv-pem-toggle');
 pemToggle.id = 'vaultEntryPemToggle';
 pemToggle.type = 'checkbox';
 pemToggleLabel.append(pemToggle, vaultNode('span', '', vaultT('여러 줄 키(PEM)', 'Multi-line key (PEM)')));
 const pemArea = vaultNode('textarea', 'sv-textarea sv-pem-masked sv-secret-pem');
 pemArea.id = 'vaultEntryValuePem';
 pemArea.rows = 4;
 pemArea.autocomplete = 'off';
 pemArea.spellcheck = false;
 pemArea.placeholder = '-----BEGIN PRIVATE KEY-----';
 const pemRevealLabel = vaultNode('label', 'sv-check sv-pem-reveal-row');
 const pemReveal = vaultNode('input', 'sv-check-input');
 pemReveal.id = 'vaultEntryPemReveal';
 pemReveal.type = 'checkbox';
 pemRevealLabel.append(pemReveal, vaultNode('span', '', vaultT('PEM 값 표시', 'Show PEM value')));
 pemArea.hidden = true;
 pemRevealLabel.hidden = true;
 const showHideInput = vaultNode('button', 'sv-btn sv-secret-eye', vaultT('표시', 'Show'));
 showHideInput.type = 'button';
 showHideInput.setAttribute('aria-pressed', 'false');
 const valueRow = vaultNode('div', 'sv-secret-value-row');
 valueRow.append(valueInput, showHideInput);
 showHideInput.addEventListener('click', () => {
  const reveal = valueInput.type === 'password';
  valueInput.type = reveal ? 'text' : 'password';
  showHideInput.textContent = reveal ? vaultT('숨기기', 'Hide') : vaultT('표시', 'Show');
  showHideInput.setAttribute('aria-pressed', reveal ? 'true' : 'false');
 });
 pemToggle.addEventListener('change', () => {
  pemArea.hidden = !pemToggle.checked;
  pemRevealLabel.hidden = !pemToggle.checked;
  valueRow.hidden = pemToggle.checked;
  if (!pemToggle.checked) {
   pemArea.classList.add('sv-pem-masked');
   pemReveal.checked = false;
  }
 });
 pemReveal.addEventListener('change', () => {
  pemArea.classList.toggle('sv-pem-masked', !pemReveal.checked);
 });
 const allowedBotsSet = new Set(editing ? editing.allowedBots : []);
 const botCandidates = vaultPeerBotIds();
 for (const id of allowedBotsSet) if (!botCandidates.includes(id)) botCandidates.push(id);
 const botsWrap = vaultNode('div', 'sv-bots-checks');
 botsWrap.id = 'vaultEntryAllowedBots';
 if (!botCandidates.length) botsWrap.append(vaultNode('span', 'sv-field-hint', vaultT('선택 가능한 봇이 없습니다.', 'No bots available.')));
 for (const botId of botCandidates) {
  const checkLabel = vaultNode('label', 'sv-check');
  const check = vaultNode('input', 'sv-check-input');
  check.type = 'checkbox';
  check.value = botId;
  check.name = 'allowed_bot';
  check.checked = allowedBotsSet.has(botId);
  checkLabel.append(check, vaultNode('span', '', botId));
  botsWrap.append(checkLabel);
 }
 const proxyLabel = vaultNode('label', 'sv-check');
 const proxyInput = vaultNode('input', 'sv-check-input');
 proxyInput.id = 'vaultEntryAllowProxy';
 proxyInput.type = 'checkbox';
 proxyInput.checked = Boolean(editing && editing.allowProxy);
 proxyLabel.append(proxyInput, vaultNode('span', '', vaultT('프록시 사용 허용', 'Allow proxy')));
 const leaseLabel = vaultNode('label', 'sv-check');
 const leaseInput = vaultNode('input', 'sv-check-input');
 leaseInput.id = 'vaultEntryAllowLease';
 leaseInput.type = 'checkbox';
 leaseInput.checked = Boolean(editing && editing.allowLease);
 leaseLabel.append(leaseInput, vaultNode('span', '', vaultT('임시 임대 허용', 'Allow lease')));
 const grid = vaultNode('div', 'sv-form-grid');
 grid.append(
  mkField(vaultT('이름 (고유 키)', 'Name (unique key)'), nameInput),
  mkField(vaultT('표시 이름', 'Label'), labelInput),
  mkField(vaultT('종류', 'Kind'), kindInput),
  mkField(vaultT('서비스 힌트', 'Service hint'), serviceInput),
  mkField(vaultT('주입 헤더', 'Inject header'), injectHeader),
  mkField(vaultT('주입 접두사', 'Inject prefix'), injectPrefix),
  mkField(vaultT('사용자명', 'Username'), usernameInput),
 );
 form.append(grid, subLabel);
 form.append(mkField(vaultT('비밀값', 'Secret value'), valueRow));
 form.append(pemToggleLabel, pemArea, pemRevealLabel);
 form.append(mkField(vaultT('허용 봇', 'Allowed bots'), botsWrap));
 const flags = vaultNode('div', 'sv-flags-checks');
 flags.append(proxyLabel, leaseLabel);
 form.append(flags);
 const errorNode = vaultNode('div', 'sv-error sv-entry-form-error');
 errorNode.id = 'vaultEntryFormError';
 errorNode.setAttribute('role', 'alert');
 errorNode.hidden = true;
 const actions = vaultNode('div', 'sv-actions');
 const submitBtn = vaultNode('button', 'primary sv-btn', editing ? vaultT('교체 저장', 'Save replacement') : vaultT('저장', 'Save'));
 submitBtn.type = 'submit';
 submitBtn.id = 'vaultEntrySubmitBtn';
 actions.append(submitBtn);
 if (editing) {
  const cancelBtn = vaultNode('button', 'sv-btn', vaultT('편집 취소', 'Cancel edit'));
  cancelBtn.type = 'button';
  cancelBtn.id = 'vaultEntryCancelEditBtn';
  cancelBtn.addEventListener('click', () => {
   vaultEditingEntryName = null;
   refreshVaultEntriesForm();
  });
  actions.append(cancelBtn);
 }
 form.append(errorNode, actions);
 form.addEventListener('submit', event => {
  event.preventDefault();
  if (vaultBusy) return;
  const payload = {
   name: vaultText(nameInput.value).trim(),
   label: vaultText(labelInput.value).trim(),
   kind: vaultText(kindInput.value).trim(),
   service_hint: vaultText(serviceInput.value).trim(),
   allow_subdomains: Boolean(subInput.checked),
   inject_header: vaultText(injectHeader.value).trim(),
   inject_prefix: vaultText(injectPrefix.value),
   username: vaultText(usernameInput.value).trim(),
   allowed_bots: [...botsWrap.querySelectorAll('input[type="checkbox"]:checked')].map(input => vaultText(input.value)),
   allow_proxy: Boolean(proxyInput.checked),
   allow_lease: Boolean(leaseInput.checked),
  };
  if (pemToggle.checked) {
   const pemValue = vaultText(pemArea.value).replace(/\r\n/g, '\n').trim();
   if (pemValue) payload.value = pemValue;
  } else {
   const value = vaultText(valueInput.value).trim();
   if (value) payload.value = value;
  }
  if (!payload.name) {
   vaultSetUnlockError(errorNode, vaultT('비밀값 이름을 입력해 주세요.', 'Enter a secret name.'));
   nameInput.focus();
   return;
  }
  if (!editing && !payload.value) {
   vaultSetUnlockError(errorNode, vaultT('저장할 비밀값을 입력해 주세요.', 'Enter the secret value to store.'));
   (pemToggle.checked ? pemArea : valueInput).focus();
   return;
  }
  vaultSetUnlockError(errorNode, '');
  void saveVaultEntry(payload, editing ? editing.id : null);
 });
 wrap.append(form);
 return wrap;
}

async function saveVaultEntry(payload, originalId) {
 if (vaultBusy) return;
 vaultBusy = true;
 try {
  if (originalId) {
   const patchPayload = { ...payload };
   delete patchPayload.name;
   const current = vaultEditingEntry();
   if (!patchPayload.inject_header || (current && patchPayload.inject_header === current.injectHeader)) {
    delete patchPayload.inject_header;
   }
   await vaultRequest('/api/vault/entries/' + encodeURIComponent(originalId), { method: 'PATCH', admin: true, body: patchPayload });
  } else {
   const createPayload = { ...payload };
   if (!createPayload.label) createPayload.label = createPayload.name;
   if (!createPayload.kind) createPayload.kind = 'generic';
   if (!createPayload.inject_header) createPayload.inject_header = 'Authorization';
   await vaultRequest('/api/vault/entries', { method: 'POST', admin: true, body: createPayload });
  }
  vaultEditingEntryName = null;
  await refreshSecretVaultDialog();
  vaultSetTransientStatus(vaultT('비밀값을 저장했습니다.', 'Secret saved.'), 'success');
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) {
   vaultAdminSessionToken = null;
   vaultAdminSessionExpiresAt = 0;
   vaultShowLockedWithError(vaultT('관리자 세션이 만료되었습니다. 다시 잠금 해제해 주세요.', 'The admin session expired. Unlock again.'));
   return;
  }
  const kind = vaultRequestErrorText(error);
  const errNode = vaultEl('vaultEntryFormError');
  if (errNode) vaultSetUnlockError(errNode, kind);
  else vaultSetTransientStatus(kind, 'error');
 } finally {
  vaultBusy = false;
 }
}

async function deleteVaultEntry(entryId, entryName = '') {
 if (vaultBusy) return;
 const id = vaultText(entryId).trim();
 if (!id) return;
 vaultBusy = true;
 try {
  await vaultRequest('/api/vault/entries/' + encodeURIComponent(id), { method: 'DELETE', admin: true });
  const editing = vaultEditingEntry();
  if (editing && editing.id === id) vaultEditingEntryName = null;
  else if (entryName && vaultEditingEntryName === vaultText(entryName).trim() && !editing) vaultEditingEntryName = null;
  await refreshSecretVaultDialog();
  vaultSetTransientStatus(vaultT('비밀값을 삭제했습니다.', 'Secret deleted.'), 'success');
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) {
   vaultAdminSessionToken = null;
   vaultAdminSessionExpiresAt = 0;
   vaultShowLockedWithError(vaultT('관리자 세션이 만료되었습니다. 다시 잠금 해제해 주세요.', 'The admin session expired. Unlock again.'));
   return;
  }
  vaultSetTransientStatus(vaultRequestErrorText(error), 'error');
 } finally {
  vaultBusy = false;
 }
}

function vaultRequestErrorText(error) {
 const detail = error && error.message ? vaultText(error.message) : '';
 return vaultT('요청에 실패했습니다.', 'Request failed.') + (detail ? ' (' + detail + ')' : '');
}

function vaultNormalizeBotKey(item) {
 const raw = item && typeof item === 'object' ? item : {};
 return {
  raw,
  id: vaultText(raw.id != null ? raw.id : (raw.bot_key_id != null ? raw.bot_key_id : (raw.key_id != null ? raw.key_id : raw.bot_id))).trim(),
  botId: vaultText(raw.bot_id != null ? raw.bot_id : raw.peer_id).trim(),
  label: vaultText(raw.label).trim(),
  keyPrefix: vaultText(raw.key_prefix != null ? raw.key_prefix : raw.prefix).trim(),
  status: vaultText(raw.status != null ? raw.status : (raw.revoked === true || raw.revoked_at ? 'revoked' : 'active')).trim().toLowerCase(),
  revokedAt: vaultText(raw.revoked_at).trim(),
  createdAt: vaultText(raw.created_at).trim(),
 };
}

function renderVaultBotKeysPanel() {
 const panel = vaultEl('vaultPanelBotKeys');
 if (!panel) return;
 panel.replaceChildren();
 const listWrap = vaultNode('div', 'sv-list sv-botkeys-list');
 if (!vaultData.botKeys.length) listWrap.append(vaultNode('div', 'sv-empty', vaultT('발급된 봇 키가 없습니다.', 'No bot keys issued yet.')));
 for (const item of vaultData.botKeys) {
  const key = vaultNormalizeBotKey(item);
  if (!key.id && !key.botId) continue;
  const active = key.status !== 'revoked';
  const card = vaultNode('article', 'sv-card sv-botkey-card');
  card.dataset.keyId = key.id;
  card.dataset.botId = key.botId;
  const head = vaultNode('div', 'sv-card-head');
  head.append(vaultNode('strong', 'sv-card-title', key.label || key.botId || key.id));
  head.append(vaultNode('span', 'sv-badge sv-status-badge ' + (active ? 'is-active' : 'is-revoked'), active ? vaultT('활성', 'Active') : vaultT('폐기됨', 'Revoked')));
  card.append(head);
  const meta = vaultNode('div', 'sv-meta');
  meta.append(vaultNode('span', 'sv-meta-item', vaultT('봇', 'Bot') + ': ' + (key.botId || '-')));
  meta.append(vaultNode('code', 'sv-key-prefix', key.keyPrefix || 'vbt_…'));
  card.append(meta);
  if (key.revokedAt || key.createdAt) {
   const dates = vaultNode('div', 'sv-meta');
   if (key.createdAt) dates.append(vaultNode('span', 'sv-meta-item', vaultT('발급', 'Issued') + ': ' + key.createdAt));
   if (key.revokedAt) dates.append(vaultNode('span', 'sv-meta-item', vaultT('폐기', 'Revoked') + ': ' + key.revokedAt));
   card.append(dates);
  }
  if (active && key.id) {
   const actions = vaultNode('div', 'sv-card-actions');
   const revokeBtn = vaultNode('button', 'sv-btn danger sv-key-revoke', vaultT('폐기', 'Revoke'));
   revokeBtn.type = 'button';
   revokeBtn.addEventListener('click', () => { void revokeVaultBotKey(key.id); });
   actions.append(revokeBtn);
   card.append(actions);
  }
  listWrap.append(card);
 }
 panel.append(listWrap);
 const form = vaultNode('form', 'sv-form sv-botkey-form');
 form.id = 'vaultBotKeyForm';
 form.autocomplete = 'off';
 form.append(vaultNode('h3', 'sv-form-title', '+ ' + vaultT('봇 키 발급', 'Issue bot key')));
 const grid = vaultNode('div', 'sv-form-grid');
 const botField = vaultNode('label', 'sv-field');
 botField.append(vaultNode('span', 'sv-field-label', vaultT('봇 ID', 'Bot ID')));
 const botInput = vaultNode('input', 'sv-input');
 botInput.id = 'vaultBotKeyBotId';
 botInput.type = 'text';
 botInput.placeholder = 'bot';
 botField.append(botInput);
 const labelField = vaultNode('label', 'sv-field');
 labelField.append(vaultNode('span', 'sv-field-label', vaultT('표시 이름', 'Label')));
 const labelInput = vaultNode('input', 'sv-input');
 labelInput.id = 'vaultBotKeyLabel';
 labelInput.type = 'text';
 labelInput.maxLength = 200;
 labelInput.placeholder = vaultT('예: 배포 봇 키', 'e.g. deploy bot key');
 labelField.append(labelInput);
 grid.append(botField, labelField);
 const errorNode = vaultNode('div', 'sv-error');
 errorNode.id = 'vaultBotKeyFormError';
 errorNode.setAttribute('role', 'alert');
 errorNode.hidden = true;
 const actions = vaultNode('div', 'sv-actions');
 const issueBtn = vaultNode('button', 'primary sv-btn', '+ ' + vaultT('봇 키 발급', 'Issue bot key'));
 issueBtn.type = 'submit';
 issueBtn.id = 'vaultBotKeyIssueBtn';
 actions.append(issueBtn);
 form.append(grid, errorNode, actions);
 form.addEventListener('submit', event => {
  event.preventDefault();
  if (vaultBusy) return;
  const botId = vaultText(botInput.value).trim();
  if (!botId) {
   vaultSetUnlockError(errorNode, vaultT('봇 ID를 입력해 주세요.', 'Enter a bot ID.'));
   botInput.focus();
   return;
  }
  vaultSetUnlockError(errorNode, '');
  void issueVaultBotKey(botId, vaultText(labelInput.value).trim());
 });
 panel.append(form);
}

async function issueVaultBotKey(botId, label) {
 if (vaultBusy) return;
 vaultBusy = true;
 try {
  const result = await vaultRequest('/api/vault/bot-keys', { method: 'POST', admin: true, body: { bot_id: botId, label } });
  const rawKey = vaultText(result.key != null ? result.key
   : (result.raw_key != null ? result.raw_key
    : (result.vault_key != null ? result.vault_key
     : (result.bot_key != null && typeof result.bot_key === 'string' ? result.bot_key
      : (result.token != null ? result.token : result.secret))))).trim();
  const input = vaultEl('vaultBotKeyBotId');
  const labelInput = vaultEl('vaultBotKeyLabel');
  if (input) input.value = '';
  if (labelInput) labelInput.value = '';
  await refreshSecretVaultDialog();
  if (rawKey) {
   showVaultKeyReveal(rawKey);
   vaultSetTransientStatus(vaultT('봇 키를 발급했습니다. 원본 키는 한 번만 표시됩니다.', 'Bot key issued. The raw key is shown once.'), 'success');
  } else {
   vaultSetTransientStatus(vaultT('봇 키를 발급했습니다. 응답에 원본 키가 없습니다.', 'Bot key issued but the response did not include a raw key.'), 'error');
  }
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) {
   vaultAdminSessionToken = null;
   vaultAdminSessionExpiresAt = 0;
   vaultShowLockedWithError(vaultT('관리자 세션이 만료되었습니다. 다시 잠금 해제해 주세요.', 'The admin session expired. Unlock again.'));
   return;
  }
  const errorNode = vaultEl('vaultBotKeyFormError');
  const message = vaultRequestErrorText(error);
  if (errorNode) vaultSetUnlockError(errorNode, message);
  else vaultSetTransientStatus(message, 'error');
 } finally {
  vaultBusy = false;
 }
}

async function revokeVaultBotKey(keyId) {
 if (vaultBusy) return;
 const id = vaultText(keyId).trim();
 if (!id) return;
 vaultBusy = true;
 try {
  await vaultRequest('/api/vault/bot-keys/' + encodeURIComponent(id), { method: 'DELETE', admin: true });
  await refreshSecretVaultDialog();
  vaultSetTransientStatus(vaultT('봇 키를 폐기했습니다.', 'Bot key revoked.'), 'success');
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) {
   vaultAdminSessionToken = null;
   vaultAdminSessionExpiresAt = 0;
   vaultShowLockedWithError(vaultT('관리자 세션이 만료되었습니다. 다시 잠금 해제해 주세요.', 'The admin session expired. Unlock again.'));
   return;
  }
  vaultSetTransientStatus(vaultRequestErrorText(error), 'error');
 } finally {
  vaultBusy = false;
 }
}

function showVaultKeyReveal(rawKey) {
 const value = vaultText(rawKey).trim();
 if (!value) return;
 const dlg = vaultEl('vaultKeyRevealDialog');
 const input = vaultEl('vaultKeyRevealValue');
 if (input) {
  input.value = value;
  input.type = 'text';
 }
 if (dlg && !dlg.open) {
  try { dlg.showModal(); } catch { dlg.open = true; }
 }
 if (input && typeof input.focus === 'function') input.focus();
 if (input && typeof input.select === 'function') input.select();
}

function closeVaultKeyReveal() {
 const dlg = vaultEl('vaultKeyRevealDialog');
 const input = vaultEl('vaultKeyRevealValue');
 if (input) input.value = '';
 if (dlg && dlg.open) {
  try { dlg.close(); } catch {}
 }
}

function vaultNormalizeLease(item) {
 const raw = item && typeof item === 'object' ? item : {};
 const rawStatus = vaultText(raw.status).trim().toLowerCase();
 const expiresMs = (() => {
  const rawExpires = raw.expires_at != null ? raw.expires_at : (raw.expires ? raw.expires : null);
  if (typeof rawExpires === 'number' && Number.isFinite(rawExpires)) return rawExpires > 1e12 ? rawExpires : rawExpires * 1000;
  if (typeof rawExpires === 'string' && rawExpires.trim()) {
   const parsed = Date.parse(rawExpires);
   if (Number.isFinite(parsed)) return parsed;
   const num = Number(rawExpires);
   if (Number.isFinite(num)) return num > 1e12 ? num : num * 1000;
  }
  return 0;
 })();
 const ttl = Number(raw.ttl_seconds != null ? raw.ttl_seconds : raw.ttl);
 const computedStatus = rawStatus || (expiresMs && expiresMs <= Date.now() ? 'expired' : 'active');
 return {
  raw,
  id: vaultText(raw.id != null ? raw.id : (raw.lease_id != null ? raw.lease_id : raw.leaseId)).trim(),
  entryName: vaultText(raw.entry_name != null ? raw.entry_name : raw.entry).trim(),
  botId: vaultText(raw.bot_id != null ? raw.bot_id : raw.peer_id).trim(),
  status: computedStatus.toLowerCase(),
  expiresMs,
  ttlSeconds: Number.isFinite(ttl) && ttl > 0 ? ttl : 0,
 };
}

function vaultLeaseStatusLabel(status) {
 const key = vaultText(status).trim().toLowerCase();
 if (key === 'active') return vaultT('활성', 'Active') + ' (active)';
 if (key === 'expired') return vaultT('만료됨', 'Expired') + ' (expired)';
 if (key === 'redeemed') return vaultT('사용됨', 'Redeemed') + ' (redeemed)';
 if (key === 'revoked') return vaultT('폐기됨', 'Revoked') + ' (revoked)';
 return vaultT('상태', 'Status') + ' (' + key + ')';
}

function vaultLeaseExpiryText(lease) {
 if (lease.status !== 'active') return vaultLeaseStatusLabel(lease.status);
 if (lease.expiresMs) {
  const remaining = Math.ceil((lease.expiresMs - Date.now()) / 1000);
  if (remaining <= 0) return vaultT('만료됨', 'Expired') + ' (expired)';
  if (remaining < 60) return vaultT(remaining + '초 남음', remaining + 's left');
  if (remaining < 3600) return vaultT(Math.floor(remaining / 60) + '분 남음', Math.floor(remaining / 60) + 'm left');
  return vaultT(Math.floor(remaining / 3600) + '시간 남음', Math.floor(remaining / 3600) + 'h left');
 }
 if (lease.ttlSeconds) return vaultT(lease.ttlSeconds + '초 TTL', lease.ttlSeconds + 's TTL');
 return vaultLeaseStatusLabel(lease.status);
}

function renderVaultLeasesPanel() {
 const panel = vaultEl('vaultPanelLeases');
 if (!panel) return;
 panel.replaceChildren();
 const listWrap = vaultNode('div', 'sv-list sv-leases-list');
 if (!vaultData.leases.length) listWrap.append(vaultNode('div', 'sv-empty', vaultT('임대 기록이 없습니다.', 'No leases.')));
 for (const item of vaultData.leases) {
  const lease = vaultNormalizeLease(item);
  if (!lease.id && !lease.entryName) continue;
  const card = vaultNode('article', 'sv-card sv-lease-card');
  card.dataset.leaseId = lease.id;
  card.dataset.leaseStatus = lease.status;
  const head = vaultNode('div', 'sv-card-head');
  head.append(vaultNode('strong', 'sv-card-title', lease.entryName || lease.id));
  head.append(vaultNode('span', 'sv-badge sv-lease-status is-' + (lease.status || 'unknown'), vaultLeaseStatusLabel(lease.status)));
  card.append(head);
  const meta = vaultNode('div', 'sv-meta');
  meta.append(vaultNode('span', 'sv-meta-item', vaultT('비밀값', 'Secret') + ': ' + (lease.entryName || '-')));
  meta.append(vaultNode('span', 'sv-meta-item', vaultT('봇', 'Bot') + ': ' + (lease.botId || '-')));
  if (lease.ttlSeconds) meta.append(vaultNode('span', 'sv-meta-item', 'TTL: ' + lease.ttlSeconds + vaultT('초', 's')));
  card.append(meta);
  card.append(vaultNode('div', 'sv-row sv-lease-expiry', vaultLeaseExpiryText(lease)));
  if (lease.status === 'active' && lease.id) {
   const actions = vaultNode('div', 'sv-card-actions');
   const revokeBtn = vaultNode('button', 'sv-btn danger sv-lease-revoke', vaultT('즉시 폐기', 'Revoke now'));
   revokeBtn.type = 'button';
   revokeBtn.addEventListener('click', () => { void revokeVaultLease(lease.id); });
   actions.append(revokeBtn);
   card.append(actions);
  }
  listWrap.append(card);
 }
 panel.append(listWrap);
}

async function revokeVaultLease(leaseId) {
 if (vaultBusy) return;
 const id = vaultText(leaseId).trim();
 if (!id) return;
 vaultBusy = true;
 try {
  await vaultRequest('/api/vault/leases/' + encodeURIComponent(id) + '/revoke', { method: 'POST', admin: true, body: {} });
  await refreshSecretVaultDialog();
  vaultSetTransientStatus(vaultT('임대를 즉시 폐기했습니다.', 'Lease revoked.'), 'success');
 } catch (error) {
  if (error && (error.status === 401 || error.status === 403)) {
   vaultAdminSessionToken = null;
   vaultAdminSessionExpiresAt = 0;
   vaultShowLockedWithError(vaultT('관리자 세션이 만료되었습니다. 다시 잠금 해제해 주세요.', 'The admin session expired. Unlock again.'));
   return;
  }
  vaultSetTransientStatus(vaultRequestErrorText(error), 'error');
 } finally {
  vaultBusy = false;
 }
}

function vaultNormalizeAudit(item) {
 const raw = item && typeof item === 'object' ? item : {};
 return {
  action: vaultText(raw.action != null ? raw.action : raw.event).trim(),
  entryName: vaultText(raw.entry_name != null ? raw.entry_name : (raw.entry != null ? raw.entry : raw.name)).trim(),
  botId: vaultText(raw.bot_id != null ? raw.bot_id : raw.peer_id).trim(),
  actor: vaultText(raw.actor != null ? raw.actor : raw.actor_id).trim(),
  detail: vaultText(raw.detail != null ? raw.detail : (raw.message != null ? raw.message : raw.summary)).trim(),
  timestamp: vaultText(raw.timestamp != null ? raw.timestamp
   : (raw.created_at != null ? raw.created_at
    : (raw.at != null ? raw.at : (raw.ts != null ? raw.ts : raw.time)))).trim(),
 };
}

function renderVaultAuditPanel() {
 const panel = vaultEl('vaultPanelAudit');
 if (!panel) return;
 panel.replaceChildren();
 const listWrap = vaultNode('div', 'sv-list sv-audit-list');
 if (!vaultData.audit.length) listWrap.append(vaultNode('div', 'sv-empty', vaultT('감사 로그가 없습니다.', 'No audit logs.')));
 for (const item of vaultData.audit) {
  const entry = vaultNormalizeAudit(item);
  const card = vaultNode('article', 'sv-card sv-audit-card');
  const head = vaultNode('div', 'sv-card-head');
  head.append(vaultNode('span', 'sv-badge sv-audit-action', entry.action || vaultT('작업', 'Action')));
  if (entry.timestamp) head.append(vaultNode('time', 'sv-audit-time', entry.timestamp));
  card.append(head);
  const meta = vaultNode('div', 'sv-meta');
  if (entry.entryName) meta.append(vaultNode('span', 'sv-meta-item', vaultT('비밀값', 'Secret') + ': ' + entry.entryName));
  if (entry.botId) meta.append(vaultNode('span', 'sv-meta-item', vaultT('봇', 'Bot') + ': ' + entry.botId));
  if (entry.actor) meta.append(vaultNode('span', 'sv-meta-item', vaultT('주체', 'Actor') + ': ' + entry.actor));
  if (meta.childNodes.length) card.append(meta);
  if (entry.detail) card.append(vaultNode('div', 'sv-audit-detail', entry.detail));
  listWrap.append(card);
 }
 panel.append(listWrap);
}

function refreshVaultEntriesForm() {
 const panel = vaultEl('vaultPanelEntries');
 if (!panel) return;
 const old = panel.querySelector('.sv-entry-form-card');
 const fresh = renderVaultEntriesForm();
 if (old && old.parentNode) old.parentNode.replaceChild(fresh, old);
 else panel.append(fresh);
}

function renderVaultPanels() {
 renderVaultEntriesPanel();
 renderVaultBotKeysPanel();
 renderVaultLeasesPanel();
 renderVaultAuditPanel();
 vaultApplyActiveTab();
}

function vaultApplyActiveTab() {
 const active = VAULT_TABS.includes(vaultActiveTab) ? vaultActiveTab : 'entries';
 for (const tab of VAULT_TABS) {
  const btn = vaultEl('vaultTab' + tab.split('-').map(part => part.charAt(0).toUpperCase() + part.slice(1)).join(''));
  if (btn) {
   const selected = tab === active;
   btn.setAttribute('aria-selected', selected ? 'true' : 'false');
   btn.classList.toggle('is-active', selected);
  }
  const panelId = 'vaultPanel' + tab.split('-').map(part => part.charAt(0).toUpperCase() + part.slice(1)).join('');
  const panel = vaultEl(panelId);
  if (panel) panel.hidden = tab !== active;
 }
}

function setVaultActiveTab(tab) {
 const next = vaultText(tab).trim();
 if (!VAULT_TABS.includes(next)) return;
 vaultActiveTab = next;
 vaultApplyActiveTab();
}

function openSecretVaultDialog() {
 const dlg = vaultEl('secretVaultDialog');
 if (!dlg) return;
 if (!dlg.open) {
  try { dlg.showModal(); } catch { dlg.open = true; }
 }
 vaultSetStatusMessage('');
 vaultSetMode('loading');
 void refreshSecretVaultDialog();
}

function closeSecretVaultDialog() {
 const dlg = vaultEl('secretVaultDialog');
 if (dlg && dlg.open) {
  try { dlg.close(); } catch {}
 }
}

function wireSecretVaultUi() {
 if (vaultUiWired) return;
 vaultUiWired = true;
 const topActions = document.querySelector('.top-actions');
 const trigger = vaultNode('button', 'mob-secondary secret-vault-trigger', '');
 trigger.type = 'button';
 trigger.id = 'secretVaultBtn';
 trigger.setAttribute('aria-haspopup', 'dialog');
 trigger.setAttribute('aria-controls', 'secretVaultDialog');
 trigger.setAttribute('aria-label', vaultT('시크릿 볼트 열기', 'Open Secret Vault'));
 trigger.title = vaultT('시크릿 볼트', 'Secret Vault');
 const iconSpan = vaultNode('span', 'kub-ico-slot', '');
 iconSpan.setAttribute('data-kub-ico', 'key');
 iconSpan.setAttribute('data-kub-size', 'sm');
 iconSpan.setAttribute('aria-hidden', 'true');
 const labelSpan = vaultNode('span', 'btn-lbl kub-lbl', vaultT('볼트', 'Vault'));
 trigger.append(iconSpan, labelSpan);
 if (typeof setKubSlotIcon === 'function') {
  try { setKubSlotIcon(trigger, 'key', 'sm'); } catch {}
 }
 const mobileBtn = vaultEl('mobileMenuBtn');
 if (mobileBtn && mobileBtn.parentNode) mobileBtn.parentNode.insertBefore(trigger, mobileBtn);
 else if (topActions) topActions.append(trigger);
 trigger.addEventListener('click', () => {
  try { if (typeof closeMoreToolsMenu === 'function') closeMoreToolsMenu(); } catch {}
  openSecretVaultDialog();
 });

 const dlg = vaultEl('secretVaultDialog');
 if (dlg) {
  dlg.addEventListener('click', event => { if (event.target === dlg) closeSecretVaultDialog(); });
  dlg.addEventListener('cancel', event => { event.preventDefault(); closeSecretVaultDialog(); });
 }
 const closeBtn = vaultEl('secretVaultCloseBtn');
 if (closeBtn) closeBtn.addEventListener('click', closeSecretVaultDialog);

 const unlockForm = vaultEl('vaultDialogUnlockForm');
 if (unlockForm) {
  unlockForm.addEventListener('submit', async event => {
   event.preventDefault();
   const submitBtn = vaultEl('vaultDialogUnlockBtn');
   if (submitBtn) submitBtn.disabled = true;
   const tokenValue = await vaultSubmitAdminKey(vaultEl('vaultDialogAdminKey') ? vaultEl('vaultDialogAdminKey').value : '', vaultEl('vaultDialogUnlockError'));
   if (submitBtn) submitBtn.disabled = false;
   if (!tokenValue) return;
   const keyInput = vaultEl('vaultDialogAdminKey');
   if (keyInput) keyInput.value = '';
   vaultSetStatusMessage('');
   await refreshSecretVaultDialog();
  });
 }

 for (const tab of VAULT_TABS) {
  const tabId = 'vaultTab' + tab.split('-').map(part => part.charAt(0).toUpperCase() + part.slice(1)).join('');
  const btn = vaultEl(tabId);
  if (btn) btn.addEventListener('click', () => setVaultActiveTab(tab));
 }
 vaultApplyActiveTab();

 const lockBtn = vaultEl('vaultLockBtn');
 if (lockBtn) lockBtn.addEventListener('click', () => {
  vaultAdminSessionToken = null;
  vaultAdminSessionExpiresAt = 0;
  vaultData = { entries: [], botKeys: [], leases: [], audit: [], loaded: false };
  vaultEditingEntryName = null;
  vaultSetTransientStatus('');
  vaultSetStatusMessage(vaultT('볼트 잠금을 해제해야 관리할 수 있습니다.', 'Unlock the vault to manage secrets.'));
  vaultSetMode('locked');
  const keyInput = vaultEl('vaultDialogAdminKey');
  if (keyInput) keyInput.focus();
 });

 const unlockDlg = vaultEl('vaultUnlockDialog');
 if (unlockDlg) {
  unlockDlg.addEventListener('cancel', event => { event.preventDefault(); vaultResolveUnlock(null); });
  unlockDlg.addEventListener('click', event => { if (event.target === unlockDlg) vaultResolveUnlock(null); });
 }
 const unlockCloseBtn = vaultEl('vaultUnlockCloseBtn');
 if (unlockCloseBtn) unlockCloseBtn.addEventListener('click', () => vaultResolveUnlock(null));
 const unlockCancelBtn = vaultEl('vaultUnlockCancelBtn');
 if (unlockCancelBtn) unlockCancelBtn.addEventListener('click', () => vaultResolveUnlock(null));
 const unlockDialogForm = vaultEl('vaultUnlockForm');
 if (unlockDialogForm) {
  unlockDialogForm.addEventListener('submit', async event => {
   event.preventDefault();
   const submitBtn = vaultEl('vaultUnlockSubmitBtn');
   if (submitBtn) submitBtn.disabled = true;
   const keyInput = vaultEl('vaultUnlockAdminKey');
   const tokenValue = await vaultSubmitAdminKey(keyInput ? keyInput.value : '', vaultEl('vaultUnlockError'));
   if (submitBtn) submitBtn.disabled = false;
   if (!tokenValue) return;
   if (keyInput) keyInput.value = '';
   vaultResolveUnlock(tokenValue);
   if (vaultEl('secretVaultDialog') && vaultEl('secretVaultDialog').open) void refreshSecretVaultDialog();
  });
 }

 const revealDlg = vaultEl('vaultKeyRevealDialog');
 if (revealDlg) {
  revealDlg.addEventListener('cancel', event => { event.preventDefault(); closeVaultKeyReveal(); });
  revealDlg.addEventListener('click', event => { if (event.target === revealDlg) closeVaultKeyReveal(); });
 }
 const revealClose = vaultEl('vaultKeyRevealCloseBtn');
 if (revealClose) revealClose.addEventListener('click', closeVaultKeyReveal);
 const revealCloseAction = vaultEl('vaultKeyRevealCloseActionBtn');
 if (revealCloseAction) revealCloseAction.addEventListener('click', closeVaultKeyReveal);
 const revealCopy = vaultEl('vaultKeyRevealCopyBtn');
 if (revealCopy) revealCopy.addEventListener('click', async () => {
  const input = vaultEl('vaultKeyRevealValue');
  const value = input ? input.value : '';
  if (!value) return;
  if (typeof copyPlainText === 'function') {
   try { await copyPlainText(value, revealCopy); return; } catch {}
  }
  try {
   if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') await navigator.clipboard.writeText(value);
  } catch {}
  const original = revealCopy.textContent;
  revealCopy.textContent = vaultT('복사됨', 'Copied');
  setTimeout(() => { if (revealCopy.textContent === vaultT('복사됨', 'Copied')) revealCopy.textContent = original; }, 1600);
 });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', wireSecretVaultUi);
else wireSecretVaultUi();
