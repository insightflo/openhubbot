// --- HubBot Web Search settings card (W2 web UI): Firecrawl / Tavily ---
// Sync + payload helpers for the #hubbotWebSearchSection card at the end of
// the Key (API 키) panel in the HubBot settings dialog. The card is static
// markup in markup/10-dialogs-core.html; this module only reads and writes
// form values (value/checked/textContent), never raw HTML string injection,
// and reuses the shared key-status helpers from 70-hubbot-drawer.js.
// Contract (PUT /api/hubbot/config): web_search_provider is always sent and
// normalizes to firecrawl | tavily; firecrawl_api_key / tavily_api_key are
// only sent when a new key was typed; clear_* flags are only sent when the
// matching delete checkbox is checked. GET replies expose
// has_firecrawl_api_key / firecrawl_api_key_hint (and the tavily pair), so
// saved keys are shown masked and never round-tripped to the client.
function hubBotWebSearchKeySaved(src, flagKey, hintKey) {
 return hubBotKeySavedFlag(src[flagKey]) || Boolean(text(src[hintKey]).trim());
}
function hubBotWebSearchProvider(value) {
 return text(value).trim().toLowerCase() === 'tavily' ? 'tavily' : 'firecrawl';
}
function syncHubBotWebSearchUi(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const providerSel = $('hubbotWebSearchProvider');
 if (providerSel) providerSel.value = hubBotWebSearchProvider(src.web_search_provider);
 if ($('hubbotFirecrawlApiKey')) $('hubbotFirecrawlApiKey').value = '';
 if ($('hubbotFirecrawlApiKeyClear')) $('hubbotFirecrawlApiKeyClear').checked = false;
 if ($('hubbotTavilyApiKey')) $('hubbotTavilyApiKey').value = '';
 if ($('hubbotTavilyApiKeyClear')) $('hubbotTavilyApiKeyClear').checked = false;
 const firecrawlHint = $('hubbotFirecrawlApiKeyHint');
 if (firecrawlHint) firecrawlHint.textContent = hubBotKeyStatusText(hubBotWebSearchKeySaved(src, 'has_firecrawl_api_key', 'firecrawl_api_key_hint'), src.firecrawl_api_key_hint);
 const tavilyHint = $('hubbotTavilyApiKeyHint');
 if (tavilyHint) tavilyHint.textContent = hubBotKeyStatusText(hubBotWebSearchKeySaved(src, 'has_tavily_api_key', 'tavily_api_key_hint'), src.tavily_api_key_hint);
}
function collectHubBotWebSearchFormValues() {
 return {
  provider: $('hubbotWebSearchProvider') ? $('hubbotWebSearchProvider').value : 'firecrawl',
  firecrawlApiKey: $('hubbotFirecrawlApiKey') ? $('hubbotFirecrawlApiKey').value : '',
  clearFirecrawlApiKey: Boolean($('hubbotFirecrawlApiKeyClear') && $('hubbotFirecrawlApiKeyClear').checked),
  tavilyApiKey: $('hubbotTavilyApiKey') ? $('hubbotTavilyApiKey').value : '',
  clearTavilyApiKey: Boolean($('hubbotTavilyApiKeyClear') && $('hubbotTavilyApiKeyClear').checked),
 };
}
function buildHubBotWebSearchPayload(values) {
 const v = hubBotPlainObject(values) || collectHubBotWebSearchFormValues();
 const payload = { web_search_provider: hubBotWebSearchProvider(v.provider) };
 const firecrawlKey = text(v.firecrawlApiKey).trim();
 if (firecrawlKey) payload.firecrawl_api_key = firecrawlKey;
 if (v.clearFirecrawlApiKey === true) payload.clear_firecrawl_api_key = true;
 const tavilyKey = text(v.tavilyApiKey).trim();
 if (tavilyKey) payload.tavily_api_key = tavilyKey;
 if (v.clearTavilyApiKey === true) payload.clear_tavily_api_key = true;
 return payload;
}

// --- HubBot model tiers: fast/default card + frontier (auto-promote) card ---
// The 모델 설정 tab owns three cards: the saved primary model, the optional
// frontier model used for hard plans/verification, and the error fallback.
// Everything here is a top-level function declaration on purpose: this module
// must not introduce top-level `let`/`const` state (the module-count and
// line-cap gates depend on it), so hydration flags live on function objects.
function hubBotFrontierProviderCatalog() {
 return [
  { id: 'none', labelKo: '사용 안 함 (기본 모델만 사용)', labelEn: 'Off (primary model only)', baseUrl: '', model: '', needsBaseUrl: false, needsKey: false },
  { id: 'anthropic', labelKo: 'Anthropic (Claude)', labelEn: 'Anthropic (Claude)', baseUrl: 'https://api.anthropic.com', model: 'claude-opus-4-1', needsBaseUrl: false, needsKey: true },
  { id: 'openai', labelKo: 'OpenAI', labelEn: 'OpenAI', baseUrl: 'https://api.openai.com/v1', model: 'gpt-5.1', needsBaseUrl: false, needsKey: true },
  { id: 'gemini', labelKo: 'Google Gemini', labelEn: 'Google Gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-pro', needsBaseUrl: false, needsKey: true },
  { id: 'zai', labelKo: 'Z.AI · GLM', labelEn: 'Z.AI · GLM', baseUrl: 'https://api.z.ai/api/coding/paas/v4', model: 'glm-5.3', needsBaseUrl: false, needsKey: true },
  { id: 'openrouter', labelKo: 'OpenRouter', labelEn: 'OpenRouter', baseUrl: 'https://openrouter.ai/api/v1', model: 'openai/gpt-5.1', needsBaseUrl: false, needsKey: true },
  { id: 'opencode', labelKo: 'OpenCode Zen', labelEn: 'OpenCode Zen', baseUrl: 'https://opencode.ai/zen/v1', model: 'deepseek-v4.1-flash-free', needsBaseUrl: false, needsKey: false },
  { id: 'ocx-proxy', labelKo: 'OpenCodex 게이트웨이 (ocx)', labelEn: 'OpenCodex gateway (ocx)', baseUrl: 'http://127.0.0.1:8080/v1', model: 'glm-zcode/glm-5.3', needsBaseUrl: true, needsKey: false },
  { id: 'ollama', labelKo: 'Ollama (로컬)', labelEn: 'Ollama (local)', baseUrl: 'http://127.0.0.1:11434/v1', model: 'llama3.1', needsBaseUrl: true, needsKey: false },
  { id: 'openai-compat', labelKo: 'Custom OpenAI 호환', labelEn: 'Custom OpenAI-compatible', baseUrl: '', model: '', needsBaseUrl: true, needsKey: true },
  { id: 'anthropic-compat', labelKo: 'Custom Anthropic 호환', labelEn: 'Custom Anthropic-compatible', baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5', needsBaseUrl: true, needsKey: true },
 ];
}
function hubBotFallbackProviderCatalog() {
 return [
  { id: 'none', labelKo: '미사용', labelEn: 'Unused', baseUrl: '', model: '', needsBaseUrl: false, needsKey: false },
  { id: 'opencode', labelKo: 'OpenCode(무료)', labelEn: 'OpenCode (free)', baseUrl: 'https://opencode.ai/zen/v1', model: 'deepseek-v4.1-flash-free', needsBaseUrl: false, needsKey: false },
  { id: 'anthropic', labelKo: 'Anthropic', labelEn: 'Anthropic', baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5', needsBaseUrl: false, needsKey: true },
  { id: 'openai', labelKo: 'OpenAI', labelEn: 'OpenAI', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', needsBaseUrl: false, needsKey: true },
  { id: 'gemini', labelKo: 'Google Gemini', labelEn: 'Google Gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash', needsBaseUrl: false, needsKey: true },
 ];
}
function hubBotTierProviderCatalog(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const raw = Array.isArray(src.providers) ? src.providers : [];
 const out = [];
 const seen = {};
 const addEntry = (entry, fallbackLabel) => {
  if (!entry || typeof entry !== 'object') return;
  let id = text(entry.id).trim();
  if (!id) return;
  if (id === 'google') id = 'gemini';
  if (id === 'custom') return;
  if (['none', 'websearch', 'web-search', 'decision'].indexOf(id) >= 0) return;
  if (seen[id]) return;
  seen[id] = true;
  const def = typeof hubBotProviderDefaultsFor === 'function' ? hubBotProviderDefaultsFor(src, id) : null;
  const defaultsGlobal = typeof HUBBOT_PROVIDER_DEFAULTS !== 'undefined' && HUBBOT_PROVIDER_DEFAULTS ? HUBBOT_PROVIDER_DEFAULTS : {};
  const rawDef = defaultsGlobal[id] || null;
  const label = text(entry.label || fallbackLabel).trim() || id;
  out.push({
   id,
   label,
   labelKo: label,
   labelEn: label,
   authType: text(entry.auth_type).trim(),
   apiStyle: text(entry.api_style).trim(),
   baseUrl: text(entry.default_base_url).trim() || text(def && def.baseUrl).trim() || text(rawDef && rawDef.baseUrl).trim(),
   model: text(entry.default_model).trim() || text(def && def.model).trim() || text(rawDef && rawDef.model).trim(),
   savedModel: text(entry.saved_model).trim(),
   savedBaseUrl: text(entry.saved_base_url).trim(),
   requiresApiKey: entry.requires_api_key !== false,
   cli: text(entry.cli).trim(),
  });
 };
 for (const entry of raw) addEntry(entry);
 if (!out.length) {
  const catalog = typeof hubBotProviderCatalog === 'function' ? hubBotProviderCatalog(src) : [];
  for (const entry of catalog) {
   addEntry({ id: entry.id, label: entry.label, auth_type: 'api_key', default_base_url: entry.baseUrl, default_model: entry.model }, entry.label);
  }
  const auth = typeof HUBBOT_AUTH_PROVIDERS !== 'undefined' && Array.isArray(HUBBOT_AUTH_PROVIDERS) ? HUBBOT_AUTH_PROVIDERS : [];
  for (const entry of auth) addEntry({ id: entry.id, label: entry.titleKo, auth_type: 'subscription' }, entry.titleKo);
 }
 return out;
}
function hubBotTierConnectionFor(connMap, id) {
 if (!connMap || typeof connMap.get !== 'function') return null;
 const direct = connMap.get(id);
 if (direct) return direct;
 if (id === 'oauth-bearer') return connMap.get('oauth-direct') || connMap.get('ocx-proxy') || null;
 return null;
}
function hubBotIsSlotUnsupportedCliProvider(entry) {
 const id = text(entry && entry.id).trim();
 if (['chatgpt-sub', 'claude-sub', 'grok-sub', 'gemini-sub'].indexOf(id) >= 0) return true;
 const authType = text(entry && entry.authType).trim();
 const apiStyle = text(entry && entry.apiStyle).trim();
 return authType === 'subscription' && apiStyle === 'cli';
}
function hubBotEntryUsesSavedCredential(entry) {
 if (!entry) return false;
 const hint = text(entry.connectionHint);
 if (hint.indexOf('••••') >= 0) return true;
 return Boolean(text(entry.savedModel) || text(entry.savedBaseUrl));
}
function hubBotConnectedLlmProviders(cfg, opts) {
 const src = hubBotPlainObject(cfg) || {};
 const options = hubBotPlainObject(opts) || {};
 const connMap = typeof hubBotProviderConnections === 'function' ? hubBotProviderConnections(src) : new Map();
 const slotRaw = text(options.forSlot || options.slot).trim().toLowerCase();
 const forSlot = slotRaw === 'frontier' || slotRaw === 'fallback' ? slotRaw : 'primary';
 const strictSlot = forSlot === 'frontier' || forSlot === 'fallback';
 const catalog = hubBotTierProviderCatalog(src);
 const out = [];
 const seen = {};
 const push = entry => {
  if (!entry || !entry.id || seen[entry.id]) return;
  seen[entry.id] = true;
  out.push(entry);
 };
 const build = (base, preserved) => {
  const conn = hubBotTierConnectionFor(connMap, base.id);
  const label = text(base.label || base.id).trim() || base.id;
  return {
   id: base.id,
   label,
   labelKo: text(base.labelKo || label).trim() || label,
   labelEn: text(base.labelEn || label).trim() || label,
   baseUrl: text(base.baseUrl).trim(),
   model: text(base.model).trim(),
   savedModel: text(base.savedModel || (conn && conn.saved_model)).trim(),
   savedBaseUrl: text(base.savedBaseUrl || (conn && conn.saved_base_url)).trim(),
   connectionHint: text(conn && conn.connection_hint).trim(),
   connectionStatus: text(conn && conn.connection_status).trim(),
   connected: Boolean(conn && conn.connected === true),
   preserved: Boolean(preserved),
   authType: text(base.authType).trim(),
   apiStyle: text(base.apiStyle).trim(),
   requiresApiKey: base.requiresApiKey !== false,
  };
 };
 for (const base of catalog) {
  if (['websearch', 'web-search', 'decision', 'none'].indexOf(base.id) >= 0) continue;
  const conn = hubBotTierConnectionFor(connMap, base.id);
  if (!conn || conn.connected !== true) continue;
  if (strictSlot && hubBotIsSlotUnsupportedCliProvider(base)) continue;
  push(build(base, false));
 }
 const preserved = [];
 const addPreserve = value => {
  const id = text(value).trim();
  if (id && id !== 'none' && preserved.indexOf(id) < 0) preserved.push(id);
 };
 for (const key of ['preserve', 'preserved', 'stored', 'include', 'active', 'preserveId', 'preserveIds']) {
  const value = options[key];
  if (Array.isArray(value)) value.forEach(addPreserve);
  else if (typeof value === 'string') addPreserve(value);
 }
 if (strictSlot) {
  if (forSlot === 'frontier') addPreserve(src.frontier_provider);
  else {
   const chain = Array.isArray(src.fallback_models) ? src.fallback_models : [];
   addPreserve(src.fallback_provider || (chain[0] && chain[0].provider));
  }
 } else {
  if (typeof hubBotActiveProviderId === 'function') addPreserve(hubBotActiveProviderId(src));
  addPreserve(src.provider);
 }
 for (const id of preserved) {
  if (seen[id]) continue;
  if (['websearch', 'web-search', 'decision', 'none'].indexOf(id) >= 0) continue;
  let base = catalog.find(entry => entry.id === id);
  if (!base) {
   const rawList = Array.isArray(src.providers) ? src.providers : [];
   const rawEntry = rawList.find(entry => entry && typeof entry === 'object' && text(entry.id).trim() === id);
   if (rawEntry) {
    base = {
     id,
     label: text(rawEntry.label).trim() || id,
     labelKo: text(rawEntry.label).trim() || id,
     labelEn: text(rawEntry.label).trim() || id,
     baseUrl: text(rawEntry.default_base_url).trim(),
     model: text(rawEntry.default_model).trim(),
     savedModel: text(rawEntry.saved_model).trim(),
     savedBaseUrl: text(rawEntry.saved_base_url).trim(),
     authType: text(rawEntry.auth_type).trim(),
     apiStyle: text(rawEntry.api_style).trim(),
     requiresApiKey: rawEntry.requires_api_key !== false,
    };
   } else {
    base = { id, label: id, labelKo: id, labelEn: id, baseUrl: '', model: '' };
   }
  }
  const entry = build(base, true);
  // Preserved legacy/unknown IDs stay selectable even when disconnected.
  push(entry);
 }
 return out;
}
function hubBotTierProviderChoices(cfg, slot) {
 const forSlot = text(slot).trim().toLowerCase() === 'frontier'
  ? 'frontier'
  : (text(slot).trim().toLowerCase() === 'fallback' ? 'fallback' : 'primary');
 const noneLabel = forSlot === 'frontier'
  ? { ko: '사용 안 함 (기본 모델만 사용)', en: 'Off (primary model only)' }
  : (forSlot === 'fallback' ? { ko: '미사용', en: 'Unused' } : { ko: '사용 안 함 (기본 모드)', en: 'Off (basic mode)' });
 const out = [{ id: 'none', labelKo: noneLabel.ko, labelEn: noneLabel.en, baseUrl: '', model: '', savedModel: '', savedBaseUrl: '', connectionHint: '', connected: false, preserved: false }];
 for (const entry of hubBotConnectedLlmProviders(cfg, { forSlot })) {
  out.push({
   id: entry.id,
   labelKo: entry.labelKo || entry.label,
   labelEn: entry.labelEn || entry.label,
   baseUrl: entry.baseUrl,
   model: entry.model,
   savedModel: entry.savedModel,
   savedBaseUrl: entry.savedBaseUrl,
   connectionHint: entry.connectionHint,
   connected: entry.connected,
   preserved: entry.preserved,
   requiresApiKey: entry.requiresApiKey,
  });
 }
 return out;
}
function hubBotFallbackProviderChoices(cfg) {
 return hubBotTierProviderChoices(cfg, 'fallback');
}
function hubBotTierSavedOrDefaults(cfg, slot, providerId) {
 const src = hubBotPlainObject(cfg) || {};
 const wanted = text(providerId).trim() || 'none';
 const forSlot = text(slot).trim().toLowerCase() === 'frontier' ? 'frontier' : 'fallback';
 const original = forSlot === 'frontier' ? (text(src.frontier_provider).trim() || 'none') : (text(src.fallback_provider).trim() || 'none');
 if (wanted !== 'none' && wanted === original) {
  return {
   model: forSlot === 'frontier' ? text(src.frontier_model).trim() : text(src.fallback_model).trim(),
   baseUrl: forSlot === 'frontier' ? text(src.frontier_base_url).trim() : text(src.fallback_base_url).trim(),
  };
 }
 const catalog = hubBotTierProviderCatalog(src);
 const base = catalog.find(entry => entry.id === wanted);
 const connMap = typeof hubBotProviderConnections === 'function' ? hubBotProviderConnections(src) : new Map();
 const conn = hubBotTierConnectionFor(connMap, wanted);
 const savedModel = text(conn && conn.saved_model).trim();
 const savedBaseUrl = text(conn && conn.saved_base_url).trim();
 const staticList = forSlot === 'frontier' ? hubBotFrontierProviderCatalog() : hubBotFallbackProviderCatalog();
 const staticSpec = staticList.find(entry => entry.id === wanted) || null;
 const model = savedModel || (staticSpec && staticSpec.model) || (base && base.model) || '';
 const baseUrl = savedBaseUrl || (staticSpec && staticSpec.baseUrl) || (base && base.baseUrl) || '';
 return { model, baseUrl };
}
function hubBotTierProviderSpec(id, cfg, slot) {
 const src = hubBotPlainObject(cfg) || {};
 const wanted = text(id).trim() || 'none';
 const forSlot = text(slot).trim().toLowerCase() === 'frontier' ? 'frontier' : 'fallback';
 const staticList = forSlot === 'frontier' ? hubBotFrontierProviderCatalog() : hubBotFallbackProviderCatalog();
 if (wanted === 'none') return staticList[0];
 const staticSpec = staticList.find(entry => entry.id === wanted) || null;
 const catalog = hubBotTierProviderCatalog(src);
 const base = catalog.find(entry => entry.id === wanted) || null;
 const connMap = typeof hubBotProviderConnections === 'function' ? hubBotProviderConnections(src) : new Map();
 const conn = hubBotTierConnectionFor(connMap, wanted);
 const label = text((conn && conn.label) || (base && base.label) || (staticSpec && staticSpec.labelKo) || wanted).trim() || wanted;
 const savedModel = text((conn && conn.saved_model) || (base && base.savedModel)).trim();
 const savedBaseUrl = text((conn && conn.saved_base_url) || (base && base.savedBaseUrl)).trim();
 const model = savedModel || text(staticSpec && staticSpec.model).trim() || text(base && base.model).trim();
 const baseUrl = savedBaseUrl || text(staticSpec && staticSpec.baseUrl).trim() || text(base && base.baseUrl).trim();
 const needsBaseUrl = Boolean(
  (staticSpec && staticSpec.needsBaseUrl)
  || wanted === 'openai-compat'
  || wanted === 'ollama'
  || wanted === 'anthropic-compat'
  || wanted === 'ocx-proxy'
 );
 const needsKey = staticSpec ? Boolean(staticSpec.needsKey) : (base ? base.requiresApiKey !== false : true);
 return {
  id: wanted,
  labelKo: label,
  labelEn: label,
  baseUrl,
  model,
  savedModel,
  savedBaseUrl,
  needsBaseUrl,
  needsKey,
  saved: hubBotEntryUsesSavedCredential({
   savedModel,
   savedBaseUrl,
   connectionHint: text(conn && conn.connection_hint),
  }),
  connectionHint: text(conn && conn.connection_hint).trim(),
 };
}
function hubBotFrontierProviderFor(id, cfg) {
 return hubBotTierProviderSpec(id, (cfg === undefined ? (typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {}) : cfg), 'frontier');
}
function hubBotFallbackProviderSpec(id, cfg) {
 return hubBotTierProviderSpec(id, (cfg === undefined ? (typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {}) : cfg), 'fallback');
}
function hubBotFallbackSwitchValues(providerId, cfg) {
 const values = hubBotTierSavedOrDefaults(cfg, 'fallback', providerId);
 return { provider: text(providerId).trim() || 'none', model: text(values.model), baseUrl: text(values.baseUrl) };
}
function hubBotFrontierProviderKnown(id) {
 const wanted = text(id).trim();
 if (!wanted) return false;
 return hubBotFrontierProviderCatalog().some(entry => entry.id === wanted);
}
function hubBotPrimaryProviderHint(entry, provider, model) {
 if (entry && hubBotEntryUsesSavedCredential(entry)) {
  return t('제공자에 저장된 자격 증명을 사용합니다. 모델 이름만 바꿔 저장할 수 있습니다.', 'Uses credentials saved in Providers. You can change just the model name.');
 }
 if (provider && provider !== 'none') {
  return t('연결된 제공자만 표시됩니다. 모델을 바꾸면 이 탭에서 바로 저장합니다.', 'Only connected providers are listed. Change the model here and save.');
 }
 return t('제공자 관리에서 API 키를 저장하면 이 목록에 나타납니다.', 'Save an API key in Manage providers to see it here.');
}
function syncHubBotPrimaryModelSummary(providerId, model) {
 const src = hubBotPlainObject(typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {}) || {};
 const provider = text(providerId || src.provider).trim() || 'none';
 const modelName = text(model !== undefined ? model : src.model).trim();
 const activeId = provider;
 const iconHost = $('hubbotFastModelIcon');
 if (iconHost) {
  iconHost.replaceChildren(typeof hubBotProviderIconSvg === 'function' ? hubBotProviderIconSvg(activeId === 'none' ? '' : activeId) : document.createTextNode(''));
 }
 const connected = Boolean(provider) && provider !== 'none';
 const name = $('hubbotFastModelName');
 if (name) name.textContent = connected ? (modelName || provider) : t('기본 모드', 'Basic mode');
 const meta = $('hubbotFastModelMeta');
 if (meta) meta.textContent = connected ? provider + (modelName ? ' · ' + modelName : '') : t('연결된 제공자가 없습니다.', 'No connected provider yet.');
 const pill = $('hubbotFastModelPill');
 if (pill) {
  pill.className = 'hubbot-prov-row-pill ' + (connected ? 'is-ok' : 'is-off');
  pill.textContent = connected ? t('연결됨', 'Connected') : t('미연결', 'Not connected');
 }
 const state = $('hubbotFastModelState');
 if (state) state.textContent = connected ? t('현재 모델', 'Active model') : t('기본 모드', 'Basic mode');
 const jump = $('hubbotModelsEditPrimaryBtn');
 if (jump) {
  jump.dataset.primaryProvider = connected ? activeId : '';
  jump.textContent = t('제공자 관리', 'Manage providers');
 }
 const hint = $('hubbotPrimaryModelHint');
 if (hint) {
  const list = typeof hubBotConnectedLlmProviders === 'function' ? hubBotConnectedLlmProviders(src, { forSlot: 'primary' }) : [];
  const entry = list.find(item => item.id === provider) || null;
  hint.textContent = hubBotPrimaryProviderHint(entry, provider, modelName);
 }
}
function hubBotWirePrimaryModelControls() {
 const sel = $('hubbotPrimaryModelProvider');
 if (sel && !sel.dataset.modelWired) {
  sel.dataset.modelWired = '1';
  sel.addEventListener('change', () => {
   if (typeof onHubBotPrimaryModelProviderChange === 'function') onHubBotPrimaryModelProviderChange();
  });
 }
 const input = $('hubbotPrimaryModelInput');
 if (input && !input.dataset.modelWired) {
  input.dataset.modelWired = '1';
  input.addEventListener('input', () => {
   if (typeof onHubBotPrimaryModelInputChange === 'function') onHubBotPrimaryModelInputChange();
  });
 }
}
// Renders the current primary model summary + inline provider/model controls.
function renderHubBotPrimaryModelCard(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const card = $('hubbotFastModelCard');
 if (!card) return;
 hubBotWirePrimaryModelControls();
 const activeId = typeof hubBotActiveProviderId === 'function' ? hubBotActiveProviderId(src) : text(src.provider).trim();
 const savedProvider = text(activeId || src.provider).trim() || 'none';
 const sel = $('hubbotPrimaryModelProvider');
 if (sel) {
  sel.replaceChildren();
  for (const entry of hubBotTierProviderChoices(src, 'primary')) {
   const option = document.createElement('option');
   option.value = entry.id;
   option.textContent = entry.id === 'none' ? t(entry.labelKo, entry.labelEn) : (entry.labelKo || entry.labelEn || entry.id);
   sel.append(option);
  }
  if (!Array.from(sel.options).some(option => option.value === savedProvider)) {
   const option = document.createElement('option');
   option.value = savedProvider;
   option.textContent = savedProvider;
   sel.append(option);
  }
  sel.value = savedProvider;
 }
 const modelInput = $('hubbotPrimaryModelInput');
 if (modelInput) modelInput.value = text(src.model).trim();
 syncHubBotPrimaryModelSummary(savedProvider, src.model);
}
function onHubBotPrimaryModelProviderChange() {
 const sel = $('hubbotPrimaryModelProvider');
 const provider = sel ? text(sel.value).trim() || 'none' : 'none';
 const src = hubBotPlainObject(typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {}) || {};
 const original = text(src.provider).trim() || 'none';
 const list = hubBotConnectedLlmProviders(src, { forSlot: 'primary' });
 const entry = list.find(item => item.id === provider) || null;
 let model = '';
 if (provider === 'none') model = '';
 else if (provider === original) model = text(src.model).trim();
 else if (entry) model = text(entry.savedModel || entry.model).trim();
 if ($('hubbotPrimaryModelInput')) $('hubbotPrimaryModelInput').value = model;
 syncHubBotPrimaryModelSummary(provider, model);
}
function onHubBotPrimaryModelInputChange() {
 const sel = $('hubbotPrimaryModelProvider');
 const provider = sel ? text(sel.value).trim() || 'none' : 'none';
 const model = $('hubbotPrimaryModelInput') ? $('hubbotPrimaryModelInput').value : '';
 syncHubBotPrimaryModelSummary(provider, model);
}
function buildHubBotModelsPrimaryPayload(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const sel = $('hubbotPrimaryModelProvider');
 const modelInput = $('hubbotPrimaryModelInput');
 const provider = sel ? (text(sel.value).trim() || 'none') : (text(src.provider).trim() || 'none');
 const model = modelInput ? text(modelInput.value).trim() : text(src.model).trim();
 const rawEffort = typeof hubBotReasoningEffort !== 'undefined' ? hubBotReasoningEffort : (text(src.reasoning_effort).trim() || 'auto');
 let effort = text(rawEffort).trim() || 'auto';
 if (typeof hubBotNormalizeReasoningEffort === 'function') {
  const levels = typeof hubBotReasoningLevelsFor === 'function' ? hubBotReasoningLevelsFor(src, provider, model) : null;
  effort = hubBotNormalizeReasoningEffort(rawEffort, levels);
 }
 const frontier = typeof buildHubBotFrontierPayload === 'function' ? buildHubBotFrontierPayload(src) : {};
 const fallback = typeof buildHubBotFallbackPayload === 'function'
  ? buildHubBotFallbackPayload(typeof collectHubBotFallbackFormValues === 'function' ? collectHubBotFallbackFormValues() : {})
  : {};
 return { provider, model, reasoning_effort: effort, ...frontier, ...fallback };
}
function syncHubBotFrontierEffortUi() {
 const group = $('hubbotFrontierReasoningGroup');
 if (!group) return;
 const picked = text(group.dataset.effort).trim() || 'high';
 for (const btn of group.querySelectorAll('button[data-frontier-effort]')) {
  btn.setAttribute('aria-pressed', btn.dataset.frontierEffort === picked ? 'true' : 'false');
 }
}
function syncHubBotFrontierProviderHint(cfg) {
 const sel = $('hubbotFrontierProvider');
 const provider = sel ? text(sel.value).trim() || 'none' : 'none';
 const hint = $('hubbotFrontierProviderHint');
 if (!hint) return;
 const spec = hubBotFrontierProviderFor(provider, cfg);
 if (provider === 'none') {
  hint.textContent = t('어려운 계획·검증만 이 모델로 승격합니다. 자주 쓰는 모델을 고르면 평소 응답은 그대로 빠릅니다.', 'Only hard plans and verification are promoted here. A model you already trust keeps normal replies fast.');
 } else if (spec.saved) {
  hint.textContent = t('제공자에 저장된 키를 사용합니다. 다른 키를 쓰려면 아래 API Key에 입력하세요.', 'Uses the key saved in Providers. Enter a different key below to override.');
 } else {
  hint.textContent = t('연결된 제공자만 표시됩니다. 이 모델은 어려운 계획·검증에만 사용됩니다.', 'Only connected providers are listed. This model runs only for hard plans and verification.');
 }
}
function syncHubBotFrontierVisibility() {
 const sel = $('hubbotFrontierProvider');
 const provider = sel ? text(sel.value).trim() || 'none' : 'none';
 const fields = $('hubbotFrontierFields');
 if (fields) fields.hidden = provider === 'none';
 const cfg = typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {};
 const spec = hubBotFrontierProviderFor(provider, cfg);
 const baseWrap = $('hubbotFrontierBaseUrlWrap');
 if (baseWrap) baseWrap.hidden = !spec.needsBaseUrl;
 const state = $('hubbotFrontierState');
 if (state) {
  state.textContent = provider === 'none' ? t('사용 안 함', 'Off') : t('활성', 'Enabled');
  state.className = 'hubbot-card-state ' + (provider === 'none' ? '' : 'is-ok');
 }
 syncHubBotFrontierProviderHint(cfg);
 syncHubBotFrontierEffortUi();
}
function onHubBotFrontierProviderChange() {
 const sel = $('hubbotFrontierProvider');
 const provider = sel ? text(sel.value).trim() || 'none' : 'none';
 const cfg = typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {};
 const values = hubBotTierSavedOrDefaults(cfg, 'frontier', provider);
 if ($('hubbotFrontierModel')) $('hubbotFrontierModel').value = provider === 'none' ? '' : text(values.model);
 if ($('hubbotFrontierBaseUrl')) $('hubbotFrontierBaseUrl').value = provider === 'none' ? '' : text(values.baseUrl);
 syncHubBotFrontierVisibility();
}
function renderHubBotFrontierSection(cfg) {
 const section = $('hubbotFrontierSection');
 if (!section) return;
 const src = hubBotPlainObject(cfg) || {};
 const sel = $('hubbotFrontierProvider');
 if (!sel) return;
 const storedProvider = text(src.frontier_provider).trim() || 'none';
 const storedBaseUrl = text(src.frontier_base_url).trim();
 sel.replaceChildren();
 const choices = hubBotTierProviderChoices(src, 'frontier');
 for (const entry of choices) {
  const option = document.createElement('option');
  option.value = entry.id;
  option.textContent = t(entry.labelKo, entry.labelEn);
  sel.append(option);
 }
 // Preserve an unknown/stored provider id as its own option instead of
 // silently rewriting it to `none` on the next save.
 if (!choices.some(entry => entry.id === storedProvider)) {
  const option = document.createElement('option');
  option.value = storedProvider;
  option.textContent = storedProvider;
  sel.append(option);
 }
 sel.value = storedProvider;
 const spec = hubBotFrontierProviderFor(storedProvider, src);
 if ($('hubbotFrontierModel')) $('hubbotFrontierModel').value = text(src.frontier_model).trim() || spec.model;
 // Keep the stored base URL verbatim (including blank): backfilling the
 // provider default here would make an unchanged provider look edited and
 // wipe the saved frontier API key on the next save.
 if ($('hubbotFrontierBaseUrl')) $('hubbotFrontierBaseUrl').value = storedBaseUrl;
 if ($('hubbotFrontierApiKey')) $('hubbotFrontierApiKey').value = '';
 if ($('hubbotFrontierApiKeyClear')) $('hubbotFrontierApiKeyClear').checked = false;
 const keySaved = hubBotKeySavedFlag(src.has_frontier_api_key) || Boolean(text(src.frontier_api_key_hint).trim());
 const keyInput = $('hubbotFrontierApiKey');
 if (keyInput) {
  keyInput.placeholder = hubBotKeyPlaceholder(keySaved);
  keyInput.disabled = false;
 }
 const keyHint = $('hubbotFrontierApiKeyHint');
 if (keyHint) keyHint.textContent = hubBotKeyStatusText(keySaved, src.frontier_api_key_hint);
 const group = $('hubbotFrontierReasoningGroup');
 if (group) {
  const effort = text(src.frontier_reasoning_effort).trim().toLowerCase();
  group.dataset.effort = ['low', 'medium', 'high'].indexOf(effort) >= 0 ? effort : 'high';
 }
 renderHubBotFrontierSection._hydrated = true;
 renderHubBotFrontierSection._hydratedProvider = storedProvider;
 renderHubBotFrontierSection._storedBaseUrl = storedBaseUrl;
 renderHubBotFrontierSection._storedModel = text(src.frontier_model).trim();
 syncHubBotFrontierVisibility();
}
function collectHubBotFrontierFormValues() {
 const sel = $('hubbotFrontierProvider');
 const group = $('hubbotFrontierReasoningGroup');
 return {
  provider: sel ? text(sel.value).trim() || 'none' : 'none',
  model: $('hubbotFrontierModel') ? $('hubbotFrontierModel').value : '',
  baseUrl: $('hubbotFrontierBaseUrl') ? $('hubbotFrontierBaseUrl').value : '',
  apiKey: $('hubbotFrontierApiKey') ? $('hubbotFrontierApiKey').value : '',
  clearApiKey: Boolean($('hubbotFrontierApiKeyClear') && $('hubbotFrontierApiKeyClear').checked),
  effort: group ? text(group.dataset.effort).trim() || 'high' : 'high',
 };
}
// Early saves (before the models tab was ever rendered) must not blank the
// stored frontier config, so an unhydrated form returns an empty payload.
function buildHubBotFrontierPayload(cfg) {
 if (!renderHubBotFrontierSection._hydrated) return {};
 const src = hubBotPlainObject(cfg) || {};
 const v = collectHubBotFrontierFormValues();
 const spec = hubBotFrontierProviderFor(v.provider, src);
 const switching = text(v.provider).trim() !== text(renderHubBotFrontierSection._hydratedProvider).trim();
 const typedBaseUrl = text(v.baseUrl).trim();
 // Same provider: keep whatever is in the field (which may be the stored
 // value). Switched provider: the change handler already refilled the field, so
 // the only way an old endpoint could survive is if it still equals the value
 // that was stored for the previous provider. Never echo that one.
 const storedBase = text(renderHubBotFrontierSection._storedBaseUrl).trim();
 const previousDefault = text(hubBotFrontierProviderFor(renderHubBotFrontierSection._hydratedProvider, src).baseUrl).trim();
 const echoesOldProvider = switching && ((storedBase && typedBaseUrl === storedBase) || (!storedBase && typedBaseUrl && typedBaseUrl === previousDefault));
 const baseHidden = Boolean($('hubbotFrontierBaseUrlWrap') && $('hubbotFrontierBaseUrlWrap').hidden);
 // Unchanged provider: never replace a blank stored base URL with the
 // provider default (the server treats any base_url change as a credential
 // boundary and clears the saved frontier API key).
 const unchangedBlank = !switching && !storedBase && (typedBaseUrl === '' || typedBaseUrl === text(spec.baseUrl).trim());
 const baseUrl = !switching && (baseHidden || unchangedBlank)
  ? storedBase
  : (echoesOldProvider ? (spec.needsBaseUrl ? text(spec.baseUrl) : '') : typedBaseUrl);
 const payload = {
  frontier_provider: spec.id,
  frontier_model: text(v.model).trim() || spec.model,
  frontier_base_url: baseUrl,
  frontier_reasoning_effort: ['low', 'medium', 'high'].indexOf(text(v.effort).trim()) >= 0 ? text(v.effort).trim() : 'high',
 };
 const apiKey = text(v.apiKey).trim();
 if (apiKey) payload.frontier_api_key = apiKey;
 if (v.clearApiKey === true) payload.clear_frontier_api_key = true;
 return payload;
}
