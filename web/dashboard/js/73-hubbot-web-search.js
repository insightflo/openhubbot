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
  { id: 'google', labelKo: 'Google Gemini', labelEn: 'Google Gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-pro', needsBaseUrl: false, needsKey: true },
  { id: 'zai', labelKo: 'Z.AI · GLM', labelEn: 'Z.AI · GLM', baseUrl: 'https://api.z.ai/api/coding/paas/v4', model: 'glm-5.3', needsBaseUrl: false, needsKey: true },
  { id: 'openrouter', labelKo: 'OpenRouter', labelEn: 'OpenRouter', baseUrl: 'https://openrouter.ai/api/v1', model: 'openai/gpt-5.1', needsBaseUrl: false, needsKey: true },
  { id: 'opencode', labelKo: 'OpenCode Zen', labelEn: 'OpenCode Zen', baseUrl: 'https://opencode.ai/zen/v1', model: 'deepseek-v4.1-flash-free', needsBaseUrl: false, needsKey: false },
  { id: 'ocx-proxy', labelKo: 'OpenCodex 게이트웨이 (ocx)', labelEn: 'OpenCodex gateway (ocx)', baseUrl: 'http://127.0.0.1:8080/v1', model: 'glm-zcode/glm-5.3', needsBaseUrl: true, needsKey: false },
  { id: 'ollama', labelKo: 'Ollama (로컬)', labelEn: 'Ollama (local)', baseUrl: 'http://127.0.0.1:11434/v1', model: 'llama3.1', needsBaseUrl: true, needsKey: false },
  { id: 'openai-compat', labelKo: 'Custom OpenAI 호환', labelEn: 'Custom OpenAI-compatible', baseUrl: '', model: '', needsBaseUrl: true, needsKey: true },
  { id: 'anthropic-compat', labelKo: 'Custom Anthropic 호환', labelEn: 'Custom Anthropic-compatible', baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5', needsBaseUrl: true, needsKey: true },
 ];
}
function hubBotFrontierProviderFor(id) {
 const wanted = text(id).trim() || 'none';
 const catalog = hubBotFrontierProviderCatalog();
 return catalog.find(entry => entry.id === wanted) || catalog[0];
}
function hubBotFrontierProviderKnown(id) {
 const wanted = text(id).trim();
 if (!wanted) return false;
 return hubBotFrontierProviderCatalog().some(entry => entry.id === wanted);
}
// Renders the current primary model summary (icon + provider/model + status +
// the jump button that sends the user back to the provider list).
function renderHubBotPrimaryModelCard(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const card = $('hubbotFastModelCard');
 if (!card) return;
 const activeId = typeof hubBotActiveProviderId === 'function' ? hubBotActiveProviderId(src) : text(src.provider).trim();
 const iconHost = $('hubbotFastModelIcon');
 if (iconHost) {
  iconHost.replaceChildren(typeof hubBotProviderIconSvg === 'function' ? hubBotProviderIconSvg(activeId || '') : document.createTextNode(''));
 }
 const provider = text(src.provider).trim();
 const model = text(src.model).trim();
 const connected = Boolean(provider) && provider !== 'none';
 const name = $('hubbotFastModelName');
 if (name) name.textContent = connected ? (model || provider) : t('기본 모드', 'Basic mode');
 const meta = $('hubbotFastModelMeta');
 if (meta) meta.textContent = connected ? provider + (model ? ' · ' + model : '') : t('연결된 제공자가 없습니다.', 'No connected provider yet.');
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
  jump.textContent = connected ? t('제공자에서 변경', 'Change in providers') : t('제공자 연결', 'Connect a provider');
 }
}
function syncHubBotFrontierEffortUi() {
 const group = $('hubbotFrontierReasoningGroup');
 if (!group) return;
 const picked = text(group.dataset.effort).trim() || 'high';
 for (const btn of group.querySelectorAll('button[data-frontier-effort]')) {
  btn.setAttribute('aria-pressed', btn.dataset.frontierEffort === picked ? 'true' : 'false');
 }
}
function syncHubBotFrontierVisibility() {
 const sel = $('hubbotFrontierProvider');
 const provider = sel ? text(sel.value).trim() || 'none' : 'none';
 const fields = $('hubbotFrontierFields');
 if (fields) fields.hidden = provider === 'none';
 const spec = hubBotFrontierProviderFor(provider);
 const baseWrap = $('hubbotFrontierBaseUrlWrap');
 if (baseWrap) baseWrap.hidden = !spec.needsBaseUrl;
 const state = $('hubbotFrontierState');
 if (state) {
  state.textContent = provider === 'none' ? t('사용 안 함', 'Off') : t('활성', 'Enabled');
  state.className = 'hubbot-card-state ' + (provider === 'none' ? '' : 'is-ok');
 }
 syncHubBotFrontierEffortUi();
}
function onHubBotFrontierProviderChange() {
 const sel = $('hubbotFrontierProvider');
 const spec = hubBotFrontierProviderFor(sel ? sel.value : 'none');
 const modelEl = $('hubbotFrontierModel');
 // Never inherit the previous provider's model or endpoint on a switch: put
 // the new provider's defaults (or empty for a custom endpoint) in place.
 if (modelEl) modelEl.value = text(spec.model);
 const baseEl = $('hubbotFrontierBaseUrl');
 if (baseEl) baseEl.value = text(spec.baseUrl);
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
 for (const entry of hubBotFrontierProviderCatalog()) {
  const option = document.createElement('option');
  option.value = entry.id;
  option.textContent = t(entry.labelKo, entry.labelEn);
  sel.append(option);
 }
 // An unknown stored provider id is preserved as its own option instead of
 // being silently rewritten to `none` on the next save.
 if (!hubBotFrontierProviderKnown(storedProvider)) {
  const option = document.createElement('option');
  option.value = storedProvider;
  option.textContent = storedProvider;
  sel.append(option);
 }
 sel.value = storedProvider;
 const spec = hubBotFrontierProviderFor(storedProvider);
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
  keyInput.disabled = !spec.needsKey;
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
 const spec = hubBotFrontierProviderFor(v.provider);
 const switching = text(v.provider).trim() !== text(renderHubBotFrontierSection._hydratedProvider).trim();
 const typedBaseUrl = text(v.baseUrl).trim();
 // Same provider: keep whatever is in the field (which may be the stored
 // value). Switched provider: the change handler already refilled the field, so
 // the only way an old endpoint could survive is if it still equals the value
 // that was stored for the previous provider. Never echo that one.
 const storedBase = text(renderHubBotFrontierSection._storedBaseUrl).trim();
 const previousDefault = text(hubBotFrontierProviderFor(renderHubBotFrontierSection._hydratedProvider).baseUrl).trim();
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
