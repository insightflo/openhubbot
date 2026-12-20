// --- HubBot Telegram + Zero-Token Watchers (T4 web UI) ---
// Telegram connection card and watcher management card inside the HubBot
// settings dialog (운영 동작 panel). All DOM is built with
// createElement/textContent only: no innerHTML/outerHTML/insertAdjacentHTML,
// no new accent tokens (the single --teal brand accent plus semantic status
// classes carry every state), and all transitions inherit the <= 150ms
// system defaults defined by the shared tokens stylesheet.
const HUBBOT_TELEGRAM_ENDPOINT = '/api/hubbot/telegram';
const HUBBOT_WATCHERS_ENDPOINT = '/api/hubbot/watchers';
const HUBBOT_WATCHER_KIND_FALLBACK = 'page';
let hubBotTelegramState = {
 // `available` flips to false when an older hub answers 404/405/501 so the
 // card degrades to a read-only "update required" note instead of erroring.
 available: true, loaded: false, loading: false, saving: false, testing: false, resetting: false,
 config: { enabled: false, tokenHint: '', allowedChatIds: '', lastSeenChatId: '', botUsername: '' },
};
let hubBotWatchersState = {
 available: true, loaded: false, loading: false, adding: false, busyId: '', rows: [],
};
function htwErrorMessage(error, fallbackKo, fallbackEn) {
 const message = error && error.message ? String(error.message) : '';
 return message.trim() ? message : t(fallbackKo, fallbackEn);
}
function htwNormalizeChatIds(value) {
 if (Array.isArray(value)) {
  return value.map(item => text(item).trim()).filter(Boolean).join(', ');
 }
 return text(value).trim();
}
function htwTelegramBadge(state) {
 const cfg = hubBotTelegramState.config;
 if (!hubBotTelegramState.available) return { label: t('미지원', 'Unsupported'), tone: 'is-off' };
 if (cfg.enabled && (cfg.tokenHint || cfg.botUsername)) {
  const label = cfg.botUsername ? t('연결됨 ', 'Connected ') + cfg.botUsername : t('연결됨', 'Connected');
  return { label, tone: 'is-ok' };
 }
 if (!cfg.enabled && (cfg.tokenHint || cfg.botUsername)) {
  return { label: t('일시 중지', 'Paused'), tone: 'is-warn' };
 }
 return { label: t('미설정', 'Not set'), tone: '' };
}
function htwSetTelegramControlsDisabled() {
 const busy = hubBotTelegramState.saving || hubBotTelegramState.testing || hubBotTelegramState.resetting || hubBotTelegramState.loading;
 const disabled = !hubBotTelegramState.available || busy;
 for (const id of ['hubbotTelegramToken', 'hubbotTelegramChatIds', 'hubbotTelegramEnabled', 'hubbotTelegramTestBtn', 'hubbotTelegramSaveBtn', 'hubbotTelegramResetBtn', 'hubbotTelegramAllowBtn']) {
  const node = $(id);
  if (node) node.disabled = disabled;
 }
}
function htwRenderTelegramCard() {
 const cfg = hubBotTelegramState.config;
 const badge = htwTelegramBadge();
 const stateNode = $('hubbotTelegramState');
 if (stateNode) {
  stateNode.textContent = badge.label;
  stateNode.className = 'hubbot-card-state' + (badge.tone ? ' ' + badge.tone : '');
 }
 const tokenInput = $('hubbotTelegramToken');
 if (tokenInput) {
  tokenInput.value = '';
  tokenInput.placeholder = cfg.tokenHint
   ? t('저장됨: ', 'Saved: ') + cfg.tokenHint
   : '123456:ABC-DEF ' + t('예시', 'example');
 }
 const chatIdsInput = $('hubbotTelegramChatIds');
 if (chatIdsInput) chatIdsInput.value = cfg.allowedChatIds;
 const enabledInput = $('hubbotTelegramEnabled');
 if (enabledInput) enabledInput.checked = cfg.enabled;
 const allowBtn = $('hubbotTelegramAllowBtn');
 if (allowBtn) {
  allowBtn.hidden = !cfg.lastSeenChatId || !hubBotTelegramState.available ? true : false;
  allowBtn.textContent = cfg.lastSeenChatId
   ? t('최근 감지된 채팅 허용 (', 'Allow last detected chat (') + cfg.lastSeenChatId + ')'
   : t('최근 감지된 채팅 허용', 'Allow last detected chat');
 }
 const intro = $('hubbotTelegramIntro');
 if (intro) {
  intro.textContent = hubBotTelegramState.available
   ? t('텔레그램 봇을 연결하면 허브봇이 브리핑과 주의 알림을 텔레그램으로도 보냅니다.', 'Connect a Telegram bot so HubBot also delivers briefings and alerts on Telegram.')
   : t('이 허브는 텔레그램 연결을 지원하지 않습니다. 허브를 최신 버전으로 업데이트하면 사용할 수 있습니다.', 'This hub does not support Telegram integration yet. Update the hub to enable it.');
 }
 htwSetTelegramControlsDisabled();
}
async function htwLoadTelegramConfig(force = false) {
 if (hubBotTelegramState.loading || (hubBotTelegramState.loaded && !force)) return;
 hubBotTelegramState.loading = true;
 htwSetTelegramControlsDisabled();
 try {
  const res = await hubBotOptionalGet(HUBBOT_TELEGRAM_ENDPOINT + '/config');
  if (res === null) {
   hubBotTelegramState.available = false;
   hubBotTelegramState.loaded = true;
   htwRenderTelegramCard();
   return;
  }
  const raw = res && typeof res === 'object' ? res : {};
  hubBotTelegramState.available = true;
  hubBotTelegramState.config = {
   enabled: raw.enabled === true,
   tokenHint: text(raw.token_hint).trim(),
   allowedChatIds: htwNormalizeChatIds(raw.allowed_chat_ids),
   lastSeenChatId: text(raw.last_seen_chat_id).trim(),
   botUsername: text(raw.bot_username).trim(),
  };
  hubBotTelegramState.loaded = true;
  htwRenderTelegramCard();
 } catch (error) {
  status('hubbotTelegramStatus', htwErrorMessage(error, '텔레그램 설정을 불러오지 못했습니다.', 'Could not load Telegram settings.'), 'error');
 } finally {
  hubBotTelegramState.loading = false;
  htwSetTelegramControlsDisabled();
 }
}
async function htwSaveTelegramConfig() {
 const btn = $('hubbotTelegramSaveBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 hubBotTelegramState.saving = true;
 status('hubbotTelegramStatus', t('저장 중…', 'Saving…'), 'success');
 try {
  const payload = {
   enabled: Boolean($('hubbotTelegramEnabled') && $('hubbotTelegramEnabled').checked),
   allowed_chat_ids: $('hubbotTelegramChatIds') ? $('hubbotTelegramChatIds').value.trim() : '',
  };
  const tokenValue = $('hubbotTelegramToken') ? $('hubbotTelegramToken').value.trim() : '';
  if (tokenValue) payload.bot_token = tokenValue;
  const res = await api(HUBBOT_TELEGRAM_ENDPOINT + '/config', { method: 'PUT', body: JSON.stringify(payload) });
  const raw = res && typeof res === 'object' ? res : {};
  if (Object.keys(raw).length) {
   hubBotTelegramState.config = {
    enabled: raw.enabled === true,
    tokenHint: text(raw.token_hint).trim(),
    allowedChatIds: htwNormalizeChatIds(raw.allowed_chat_ids),
    lastSeenChatId: text(raw.last_seen_chat_id).trim(),
    botUsername: text(raw.bot_username).trim(),
   };
  } else {
   await htwLoadTelegramConfig(true);
  }
  htwRenderTelegramCard();
  status('hubbotTelegramStatus', t('텔레그램 설정을 저장했습니다.', 'Telegram settings saved.'), 'success');
 } catch (error) {
  status('hubbotTelegramStatus', htwErrorMessage(error, '저장하지 못했습니다.', 'Could not save.'), 'error');
 } finally {
  hubBotTelegramState.saving = false;
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  htwSetTelegramControlsDisabled();
 }
}
async function htwTestTelegramConfig() {
 const btn = $('hubbotTelegramTestBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 hubBotTelegramState.testing = true;
 status('hubbotTelegramStatus', t('연결을 확인하는 중…', 'Testing connection…'), 'success');
 try {
  const payload = {};
  const tokenValue = $('hubbotTelegramToken') ? $('hubbotTelegramToken').value.trim() : '';
  if (tokenValue) payload.bot_token = tokenValue;
  const res = await api(HUBBOT_TELEGRAM_ENDPOINT + '/test', { method: 'POST', body: JSON.stringify(payload) });
  const raw = res && typeof res === 'object' ? res : {};
  const username = text(raw.bot_username).trim();
  const ok = raw.ok === true || raw.success === true || Boolean(username);
  if (ok && username) {
   hubBotTelegramState.config.botUsername = username.startsWith('@') ? username : '@' + username;
   htwRenderTelegramCard();
   status('hubbotTelegramStatus', t('연결 성공: ', 'Connection OK: ') + hubBotTelegramState.config.botUsername, 'success');
  } else if (ok) {
   status('hubbotTelegramStatus', text(raw.message) || t('연결이 정상입니다.', 'Connection is healthy.'), 'success');
  } else {
   status('hubbotTelegramStatus', text(raw.message || raw.detail) || t('연결을 확인하지 못했습니다.', 'Connection check failed.'), 'error');
  }
 } catch (error) {
  status('hubbotTelegramStatus', htwErrorMessage(error, '연결 테스트에 실패했습니다.', 'Connection test failed.'), 'error');
 } finally {
  hubBotTelegramState.testing = false;
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  htwSetTelegramControlsDisabled();
 }
}
async function htwResetTelegramConfig() {
 const btn = $('hubbotTelegramResetBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 hubBotTelegramState.resetting = true;
 status('hubbotTelegramStatus', t('초기화하는 중…', 'Resetting…'), 'success');
 try {
  await api(HUBBOT_TELEGRAM_ENDPOINT + '/config', { method: 'DELETE' });
  status('hubbotTelegramStatus', t('텔레그램 연결을 초기화했습니다.', 'Telegram connection reset.'), 'success');
  await htwLoadTelegramConfig(true);
 } catch (error) {
  status('hubbotTelegramStatus', htwErrorMessage(error, '초기화하지 못했습니다.', 'Could not reset.'), 'error');
 } finally {
  hubBotTelegramState.resetting = false;
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  htwSetTelegramControlsDisabled();
 }
}
function htwAllowLastSeenChat() {
 const input = $('hubbotTelegramChatIds');
 const lastSeen = hubBotTelegramState.config.lastSeenChatId;
 if (!input || !lastSeen) return;
 const parts = input.value.split(',').map(part => part.trim()).filter(Boolean);
 if (!parts.some(part => part === lastSeen)) parts.push(lastSeen);
 input.value = parts.join(', ');
 input.focus();
 status('hubbotTelegramStatus', t('감지된 채팅을 허용 목록에 추가했습니다. 저장을 눌러 확정하세요.', 'Added the detected chat to the allow list. Save to confirm.'), 'success');
}
function htwParseWatcherRow(raw) {
 const item = raw && typeof raw === 'object' ? raw : {};
 return {
  id: text(item.id).trim(),
  name: text(item.name).trim() || t('이름 없는 감시자', 'Unnamed watcher'),
  kind: text(item.kind).trim() || HUBBOT_WATCHER_KIND_FALLBACK,
  url: text(item.url).trim(),
  intervalSec: Math.max(0, num(item.interval_sec)),
  triggerCount: Math.max(0, num(item.trigger_count)),
  enabled: item.enabled !== false,
  instruction: text(item.instruction).trim(),
 };
}
function htwWatcherListFromResponse(res) {
 const raw = res && typeof res === 'object' ? res : {};
 const list = Array.isArray(res) ? res : (Array.isArray(raw.watchers) ? raw.watchers : []);
 return list.map(item => htwParseWatcherRow(item));
}
function htwSetWatcherControlsDisabled() {
 const disabled = !hubBotWatchersState.available || hubBotWatchersState.loading || hubBotWatchersState.adding;
 for (const id of ['hubbotWatcherName', 'hubbotWatcherUrl', 'hubbotWatcherKind', 'hubbotWatcherInterval', 'hubbotWatcherInstruction', 'hubbotWatcherAddBtn']) {
  const node = $(id);
  if (node) node.disabled = disabled;
 }
}
function htwRenderWatchers() {
 const countNode = $('hubbotWatchersCount');
 if (countNode) {
  countNode.textContent = hubBotWatchersState.available
   ? t(hubBotWatchersState.rows.length + '개', hubBotWatchersState.rows.length + (hubBotWatchersState.rows.length === 1 ? ' watcher' : ' watchers'))
   : t('미지원', 'Unsupported');
 }
 const hint = $('hubbotWatchersHint');
 if (hint) {
  hint.textContent = hubBotWatchersState.available
   ? t('LLM 없이 URL을 주기적으로 확인해 변화를 감지하면 허브봇이 대화방에 알립니다.', 'Watchers poll URLs on a schedule without any LLM and report changes in the chat.')
   : t('이 허브는 감시자 기능을 지원하지 않습니다. 허브를 최신 버전으로 업데이트하면 사용할 수 있습니다.', 'This hub does not support watchers yet. Update the hub to enable them.');
 }
 const host = $('hubbotWatchersList');
 if (host) {
  host.replaceChildren();
  if (!hubBotWatchersState.available) {
   host.append(el('div', 'empty', t('이 허브에서는 사용할 수 없습니다.', 'Unavailable on this hub.')));
  } else if (!hubBotWatchersState.rows.length) {
   host.append(el('div', 'empty', t('등록된 감시자가 없습니다. 아래 양식으로 추가하세요.', 'No watchers yet. Add one with the form below.')));
  } else {
   for (const row of hubBotWatchersState.rows) host.append(htwBuildWatcherRow(row));
  }
 }
 htwSetWatcherControlsDisabled();
}
function htwBuildWatcherRow(row) {
 const busy = hubBotWatchersState.busyId === row.id;
 const card = el('div', 'hubbot-card');
 const head = el('div', 'hubbot-card-head');
 head.append(el('span', 'hubbot-card-title', row.name));
 const kindTag = el('span', 'hubbot-guidelines-tag', row.kind);
 kindTag.title = t('감시 종류', 'Watcher kind');
 head.append(kindTag);
 card.append(head);
 if (row.url) card.append(el('p', 'hubbot-card-note', row.url));
 const strip = el('div', 'hubbot-decision-strip');
 const intervalMetric = el('span', 'hubbot-decision-metric');
 intervalMetric.append(el('span', null, t('확인 주기', 'Interval')));
 intervalMetric.append(el('strong', null, row.intervalSec ? row.intervalSec.toLocaleString() + t('초', 's') : t('기본', 'default')));
 strip.append(intervalMetric);
 const triggerMetric = el('span', 'hubbot-decision-metric');
 triggerMetric.append(el('span', null, t('감지 횟수', 'Triggers')));
 triggerMetric.append(el('strong', null, row.triggerCount.toLocaleString()));
 strip.append(triggerMetric);
 card.append(strip);
 if (row.instruction) card.append(el('p', 'hubbot-card-note', row.instruction));
 const actions = el('div', 'hubbot-ops-actions');
 const toggleBtn = el('button', row.enabled ? 'active' : '');
 toggleBtn.type = 'button';
 toggleBtn.textContent = row.enabled ? t('켜짐', 'On') : t('꺼짐', 'Off');
 toggleBtn.setAttribute('aria-pressed', String(row.enabled));
 toggleBtn.setAttribute('aria-label', (row.enabled ? t('감시 일시 정지: ', 'Pause watcher: ') : t('감시 다시 켜기: ', 'Resume watcher: ')) + row.name);
 toggleBtn.disabled = busy;
 toggleBtn.addEventListener('click', () => void htwToggleWatcher(row.id, !row.enabled));
 actions.append(toggleBtn);
 const checkBtn = el('button');
 checkBtn.type = 'button';
 checkBtn.textContent = t('지금 확인', 'Check now');
 checkBtn.disabled = busy;
 checkBtn.addEventListener('click', () => void htwCheckWatcher(row.id));
 actions.append(checkBtn);
 const deleteBtn = el('button', 'danger');
 deleteBtn.type = 'button';
 deleteBtn.textContent = t('삭제', 'Delete');
 deleteBtn.setAttribute('aria-label', t('감시자 삭제: ', 'Delete watcher: ') + row.name);
 deleteBtn.disabled = busy;
 deleteBtn.addEventListener('click', () => void htwDeleteWatcher(row.id));
 actions.append(deleteBtn);
 card.append(actions);
 return card;
}
async function htwLoadWatchers(force = false) {
 if (hubBotWatchersState.loading || (hubBotWatchersState.loaded && !force)) return;
 hubBotWatchersState.loading = true;
 htwSetWatcherControlsDisabled();
 try {
  const res = await hubBotOptionalGet(HUBBOT_WATCHERS_ENDPOINT);
  if (res === null) {
   hubBotWatchersState.available = false;
   hubBotWatchersState.loaded = true;
   htwRenderWatchers();
   return;
  }
  hubBotWatchersState.available = true;
  hubBotWatchersState.rows = htwWatcherListFromResponse(res);
  hubBotWatchersState.loaded = true;
  htwRenderWatchers();
 } catch (error) {
  status('hubbotWatchersStatus', htwErrorMessage(error, '감시자 목록을 불러오지 못했습니다.', 'Could not load watchers.'), 'error');
 } finally {
  hubBotWatchersState.loading = false;
  htwSetWatcherControlsDisabled();
 }
}
async function htwCheckWatcher(id) {
 if (!id || hubBotWatchersState.busyId) return;
 hubBotWatchersState.busyId = id;
 htwRenderWatchers();
 status('hubbotWatchersStatus', t('확인하는 중…', 'Checking…'), 'success');
 try {
  const res = await api(HUBBOT_WATCHERS_ENDPOINT + '/' + encodeURIComponent(id) + '/check', { method: 'POST', body: '{}' });
  const raw = res && typeof res === 'object' ? res : {};
  const message = text(raw.message || raw.detail).trim();
  status('hubbotWatchersStatus', message || t('확인을 마쳤습니다.', 'Check finished.'), 'success');
  await htwLoadWatchers(true);
 } catch (error) {
  status('hubbotWatchersStatus', htwErrorMessage(error, '확인하지 못했습니다.', 'Could not check.'), 'error');
 } finally {
  hubBotWatchersState.busyId = '';
  htwRenderWatchers();
 }
}
async function htwToggleWatcher(id, enabled) {
 if (!id || hubBotWatchersState.busyId) return;
 hubBotWatchersState.busyId = id;
 htwRenderWatchers();
 try {
  await api(HUBBOT_WATCHERS_ENDPOINT + '/' + encodeURIComponent(id), { method: 'PUT', body: JSON.stringify({ enabled }) });
  for (const row of hubBotWatchersState.rows) {
   if (row.id === id) row.enabled = enabled;
  }
  status('hubbotWatchersStatus', enabled ? t('감시를 다시 켰습니다.', 'Watcher resumed.') : t('감시를 일시 정지했습니다.', 'Watcher paused.'), 'success');
 } catch (error) {
  status('hubbotWatchersStatus', htwErrorMessage(error, '상태를 바꾸지 못했습니다.', 'Could not update the watcher.'), 'error');
 } finally {
  hubBotWatchersState.busyId = '';
  htwRenderWatchers();
 }
}
async function htwDeleteWatcher(id) {
 if (!id || hubBotWatchersState.busyId) return;
 hubBotWatchersState.busyId = id;
 htwRenderWatchers();
 try {
  await api(HUBBOT_WATCHERS_ENDPOINT + '/' + encodeURIComponent(id), { method: 'DELETE' });
  hubBotWatchersState.rows = hubBotWatchersState.rows.filter(row => row.id !== id);
  status('hubbotWatchersStatus', t('감시자를 삭제했습니다.', 'Watcher deleted.'), 'success');
 } catch (error) {
  status('hubbotWatchersStatus', htwErrorMessage(error, '삭제하지 못했습니다.', 'Could not delete the watcher.'), 'error');
 } finally {
  hubBotWatchersState.busyId = '';
  htwRenderWatchers();
 }
}
async function htwAddWatcher() {
 if (hubBotWatchersState.adding) return;
 const name = $('hubbotWatcherName') ? $('hubbotWatcherName').value.trim() : '';
 const url = $('hubbotWatcherUrl') ? $('hubbotWatcherUrl').value.trim() : '';
 if (!name || !url) {
  status('hubbotWatchersStatus', t('이름과 URL을 모두 입력하세요.', 'Enter both a name and a URL.'), 'error');
  return;
 }
 const kind = ($('hubbotWatcherKind') ? $('hubbotWatcherKind').value.trim() : '') || HUBBOT_WATCHER_KIND_FALLBACK;
 const intervalSec = Math.min(86400, Math.max(30, num($('hubbotWatcherInterval') ? $('hubbotWatcherInterval').value : 0) || 300));
 const instruction = $('hubbotWatcherInstruction') ? $('hubbotWatcherInstruction').value.trim() : '';
 const btn = $('hubbotWatcherAddBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 hubBotWatchersState.adding = true;
 status('hubbotWatchersStatus', t('추가하는 중…', 'Adding…'), 'success');
 try {
  await api(HUBBOT_WATCHERS_ENDPOINT, { method: 'POST', body: JSON.stringify({ name, url, kind, interval_sec: intervalSec, instruction }) });
  for (const id of ['hubbotWatcherName', 'hubbotWatcherUrl', 'hubbotWatcherKind', 'hubbotWatcherInstruction']) {
   const node = $(id);
   if (node) node.value = '';
  }
  const intervalNode = $('hubbotWatcherInterval');
  if (intervalNode) intervalNode.value = '300';
  status('hubbotWatchersStatus', t('감시자를 추가했습니다.', 'Watcher added.'), 'success');
  await htwLoadWatchers(true);
 } catch (error) {
  status('hubbotWatchersStatus', htwErrorMessage(error, '추가하지 못했습니다.', 'Could not add the watcher.'), 'error');
 } finally {
  hubBotWatchersState.adding = false;
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  htwSetWatcherControlsDisabled();
 }
}
// --- Lazy loading wired to the 운영 동작 panel ---
// 70-hubbot-drawer.js owns the tab switching, so a MutationObserver on the
// panel `hidden` attribute is the integration point: activating the tab
// loads both cards once, leaving the tab marks the data stale (same
// reload-on-activation contract as the routines/jobs tabs), and no edit to
// 70-hubbot-drawer.js is needed.
function htwMarkStale() {
 hubBotTelegramState.loaded = false;
 hubBotWatchersState.loaded = false;
}
function htwEnsureLoaded() {
 if (!hubBotTelegramState.loaded && !hubBotTelegramState.loading) void htwLoadTelegramConfig();
 if (!hubBotWatchersState.loaded && !hubBotWatchersState.loading) void htwLoadWatchers();
}
function htwBindPanelActivation() {
 const panel = $('hubbotPanelOps');
 if (panel && !panel.dataset.htwWatched) {
  panel.dataset.htwWatched = '1';
  const observer = new MutationObserver(() => {
   if (panel.hidden) htwMarkStale();
   else htwEnsureLoaded();
  });
  observer.observe(panel, { attributes: true, attributeFilter: ['hidden'] });
 }
 const testBtn = $('hubbotTelegramTestBtn');
 if (testBtn && !testBtn.dataset.htwWired) {
  testBtn.dataset.htwWired = '1';
  testBtn.addEventListener('click', () => void htwTestTelegramConfig());
 }
 const saveBtn = $('hubbotTelegramSaveBtn');
 if (saveBtn && !saveBtn.dataset.htwWired) {
  saveBtn.dataset.htwWired = '1';
  saveBtn.addEventListener('click', () => void htwSaveTelegramConfig());
 }
 const resetBtn = $('hubbotTelegramResetBtn');
 if (resetBtn && !resetBtn.dataset.htwWired) {
  resetBtn.dataset.htwWired = '1';
  resetBtn.addEventListener('click', () => void htwResetTelegramConfig());
 }
 const allowBtn = $('hubbotTelegramAllowBtn');
 if (allowBtn && !allowBtn.dataset.htwWired) {
  allowBtn.dataset.htwWired = '1';
  allowBtn.addEventListener('click', htwAllowLastSeenChat);
 }
 const addBtn = $('hubbotWatcherAddBtn');
 if (addBtn && !addBtn.dataset.htwWired) {
  addBtn.dataset.htwWired = '1';
  addBtn.addEventListener('click', () => void htwAddWatcher());
 }
 // The dialog markup exists before this script runs, so an already visible
 // panel (deep link or restored tab state) loads immediately.
 if (panel && !panel.hidden) htwEnsureLoaded();
}
htwBindPanelActivation();
if (document.readyState === 'loading') {
 document.addEventListener('DOMContentLoaded', () => htwBindPanelActivation(), { once: true });
}
