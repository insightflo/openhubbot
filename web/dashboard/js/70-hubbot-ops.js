// --- HubBot UI helpers (start) ---
const HUBBOT_ROOM_ID = 'direct:hubbot';
const HUBBOT_PROVIDER_DEFAULTS = Object.freeze({
 openai: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4.1-mini' },
 anthropic: { baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5' },
 gemini: { baseUrl: 'https://generativelanguage.googleapis.com', model: 'gemini-2.5-flash' },
 zai: { baseUrl: 'https://api.z.ai/api/coding/paas/v4', model: 'glm-5.3' },
 'zhipu-bigmodel': { baseUrl: 'https://open.bigmodel.cn/api/coding/paas/v4', model: 'glm-5.3' },
 xai: { baseUrl: 'https://api.x.ai/v1', model: 'grok-4' },
 deepseek: { baseUrl: 'https://api.deepseek.com', model: 'deepseek-chat' },
 moonshot: { baseUrl: 'https://api.moonshot.ai/v1', model: 'kimi-k2' },
 'kimi-coding': { baseUrl: 'https://api.kimi.com/coding/v1', model: 'kimi-for-coding' },
 'qwen-cloud': { baseUrl: 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1', model: 'qwen3-coder-plus' },
 minimax: { baseUrl: 'https://api.minimax.io/v1', model: 'MiniMax-M1' },
 groq: { baseUrl: 'https://api.groq.com/openai/v1', model: 'llama-3.3-70b-versatile' },
 cerebras: { baseUrl: 'https://api.cerebras.ai/v1', model: 'llama-3.3-70b' },
 openrouter: { baseUrl: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4.1-mini' },
 ollama: { baseUrl: 'http://127.0.0.1:11434/v1', model: 'llama3.1' },
 'anthropic-compat': { baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5' },
 'ocx-proxy': { baseUrl: 'http://127.0.0.1:8080/v1', model: 'glm-zcode/glm-5.3' },
});
const HUBBOT_API_PROVIDER_FALLBACK = Object.freeze([
 { id: 'openai', label: 'OpenAI' },
 { id: 'anthropic', label: 'Anthropic (Claude)' },
 { id: 'gemini', label: 'Google Gemini' },
 { id: 'zai', label: 'Z.AI · GLM Coding Plan' },
 { id: 'zhipu-bigmodel', label: 'Zhipu BigModel (CN)' },
 { id: 'xai', label: 'xAI (Grok API)' },
 { id: 'deepseek', label: 'DeepSeek' },
 { id: 'moonshot', label: 'Moonshot (Kimi API)' },
 { id: 'kimi-coding', label: 'Kimi Coding Plan' },
 { id: 'qwen-cloud', label: 'Qwen · DashScope' },
 { id: 'minimax', label: 'MiniMax' },
 { id: 'groq', label: 'Groq' },
 { id: 'cerebras', label: 'Cerebras' },
 { id: 'openrouter', label: 'OpenRouter' },
 { id: 'ollama', label: 'Ollama / Custom OpenAI 호환' },
 { id: 'anthropic-compat', label: 'Custom Anthropic 호환' },
]);
const HUBBOT_AUTH_PROVIDERS = Object.freeze([
 { id: 'chatgpt-sub', titleKo: 'ChatGPT 구독 (Codex Device Auth)', titleEn: 'ChatGPT Subscription (Codex Device Auth)', descKo: 'Codex CLI 기기 인증으로 ChatGPT 구독을 그대로 사용합니다.', descEn: 'Reuse a ChatGPT subscription through Codex CLI device auth.' },
 { id: 'claude-sub', titleKo: 'Claude 구독 (공식 CLI 로그인)', titleEn: 'Claude Subscription (official CLI login)', descKo: '이미 로그인한 Claude CLI 세션을 감지해 연결합니다.', descEn: 'Detect and reuse an already signed-in Claude CLI session.' },
 { id: 'grok-sub', titleKo: 'Grok 구독 (Device Auth)', titleEn: 'Grok Subscription (Device Auth)', descKo: 'Grok CLI 기기 인증 코드로 구독 세션을 연결합니다.', descEn: 'Connect a subscription with a Grok CLI device-auth code.' },
 { id: 'gemini-sub', titleKo: 'Gemini 구독 (공식 CLI 로그인)', titleEn: 'Gemini Subscription (official CLI login)', descKo: '공식 Gemini CLI 로그인 세션을 감지해 연결합니다.', descEn: 'Detect and reuse an official Gemini CLI session.' },
 { id: 'ocx-proxy', preset: true, titleKo: 'OpenCodex (ocx) 로컬 게이트웨이', titleEn: 'OpenCodex (ocx) local gateway', descKo: 'Codex·Claude·Kiro·ZCode·Copilot·Kimi·Antigravity 구독을 하나의 로컬 게이트웨이로 묶어 씁니다.', descEn: 'Route Codex, Claude, Kiro, ZCode, Copilot, Kimi and Antigravity subscriptions through one local gateway.' },
]);
function hubBotProviderCatalog(config) {
 const raw = config && Array.isArray(config.providers) ? config.providers : [];
 const api = raw.filter(entry => entry && typeof entry === 'object' && entry.auth_type === 'api_key' && text(entry.id).trim());
 if (api.length) {
  return api.map(entry => {
   const id = text(entry.id).trim();
   const fallback = HUBBOT_PROVIDER_DEFAULTS[id] || { baseUrl: '', model: '' };
   return {
    id,
    label: text(entry.label).trim() || id,
    baseUrl: text(entry.default_base_url).trim() || fallback.baseUrl,
    model: text(entry.default_model).trim() || fallback.model,
   };
  });
 }
 return HUBBOT_API_PROVIDER_FALLBACK.map(entry => ({
  id: entry.id,
  label: entry.label,
  baseUrl: (HUBBOT_PROVIDER_DEFAULTS[entry.id] || {}).baseUrl || '',
  model: (HUBBOT_PROVIDER_DEFAULTS[entry.id] || {}).model || '',
 }));
}
function hubBotProviderDefaultsFor(config, providerId) {
 const id = text(providerId).trim();
 const fromCatalog = hubBotProviderCatalog(config).find(entry => entry.id === id);
 if (fromCatalog) return { baseUrl: fromCatalog.baseUrl, model: fromCatalog.model };
 const def = HUBBOT_PROVIDER_DEFAULTS[id];
 return def ? { baseUrl: def.baseUrl, model: def.model } : null;
}
function normalizeHubBotSnapshot(raw) {
 if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
 const id = text(raw.id).trim() || 'hubbot';
 const roomId = text(raw.room_id).trim() || HUBBOT_ROOM_ID;
 const mode = text(raw.mode) === 'autonomous' ? 'autonomous' : 'builtin_stage1';
 return {
  ...raw,
  id,
  room_id: roomId,
  name: text(raw.name).trim() || t('허브봇', 'HubBot'),
  display_name: text(raw.display_name || raw.name).trim() || t('허브봇', 'HubBot'),
  mode,
  activity: text(raw.activity) === 'working' ? 'working' : 'idle',
  online: raw.online !== false,
  avatar_id: text(raw.avatar_id).trim() || 'spark',
  avatar_color: text(raw.avatar_color).trim() || 'teal',
  last_message: raw.last_message && typeof raw.last_message === 'object' ? raw.last_message : null,
 };
}
function hubBotUiState(raw) {
 const hb = normalizeHubBotSnapshot(raw);
 return { available: Boolean(hb), showSidebarRow: Boolean(hb), showSettings: Boolean(hb), showWelcomeCta: Boolean(hb), snapshot: hb };
}
function hubBotModeLabel(hb) {
 return hb && hb.mode === 'autonomous' ? t('AI 자율', 'AI Auto') : t('기본 모드', 'Basic');
}
function hubBotModeStatusLine(hb) {
 if (!hb) return '';
 if (hb.mode === 'autonomous') {
  const brain = [text(hb.provider), text(hb.model)].filter(Boolean).join('/');
  return t('AI 자율', 'AI Auto') + (brain ? ' · ' + brain : '');
 }
 return t('기본 모드 (무키)', 'Basic mode (no key)');
}
function hubBotActivityLine(hb) {
 if (!hb) return '';
 if (hb.activity === 'working') return t('작업 중', 'Working') + (text(hb.activity_detail).trim() ? ' · ' + clipText(hb.activity_detail, 42) : '');
 if (hb.online === false) return t('오프라인', 'Offline');
 const reason = deriveHubBotPresenceReason(hb);
 if (reason) return presenceReasonLabel(reason);
 return t('대기 중 · 바로 대화 가능', 'Idle · ready to chat');
}
function hubBotSidebarSignature(hb) {
 if (!hb) return 'hb:none';
 const last = hb.last_message || {};
 return ['hb', hb.mode, hb.activity, text(hb.activity_detail), text(hb.summary), text(last.id), text(last.text), text(last.created_at), hb.online ? 1 : 0, hubBotNeedsCount(hb), hubBotCount(hb.active_memories_count), hubBotCount(hb.running_missions_count)].join(':');
}
function hubBotPlainObject(value) {
 return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}
const HUBBOT_CONFIG_TOP_LEVEL_KEYS = Object.freeze(['subscription_clis', 'providers', 'active_auth_flow', 'subscriptions', 'cli_status', 'default_guidelines', 'default_system_prompt', 'decision_providers', 'decision_stats']);
function hubBotConfigFromResponse(res) {
 if (!hubBotPlainObject(res)) return {};
 const config = hubBotPlainObject(res.config);
 const hubbot = hubBotPlainObject(res.hubbot);
 // Backward compat: flat payloads (no config/hubbot envelope) are used as-is.
 const merged = config ? { ...config } : (hubbot ? { ...hubbot } : { ...res });
 for (const key of HUBBOT_CONFIG_TOP_LEVEL_KEYS) {
  const raw = res[key];
  if (Array.isArray(raw)) {
   // `providers` is a list in the canonical envelope; keep the array shape intact.
   if (merged[key] == null) merged[key] = raw.slice();
   continue;
  }
  // Additive scalar fields (e.g. `default_system_prompt`) can also arrive flat at
  // the top level without a nested envelope. Prefer any nested value already found.
  if (typeof raw === 'string') {
   if (typeof merged[key] !== 'string' || !merged[key].trim()) merged[key] = raw;
   continue;
  }
  const top = hubBotPlainObject(raw);
  if (!top) continue;
  const own = hubBotPlainObject(merged[key]);
  merged[key] = own ? { ...top, ...own } : { ...top };
 }
 return merged;
}
function hubBotDefaultGuidelines(cfg) {
 const source = hubBotPlainObject(cfg) || {};
 const raw = Array.isArray(source.default_guidelines) ? source.default_guidelines : [];
 const list = [];
 for (const entry of raw) {
  const item = hubBotPlainObject(entry);
  if (!item) continue;
  const id = text(item.id).trim();
  const rule = text(item.rule).trim();
  const rawTitle = text(item.title).trim();
  if (!rawTitle && !rule) continue;
  const title = rawTitle || clipText(rule, 40) || id;
  list.push({ id, category: text(item.category).trim(), title, rule });
 }
 return list;
}
function hubBotDefaultSystemPrompt(cfg) {
 const source = hubBotPlainObject(cfg) || {};
 return text(source.default_system_prompt).trim();
}
function hubBotSubscriptionCliKeys(providerId) {
 const id = text(providerId).trim();
 if (!id) return [];
 const aliases = { 'chatgpt-sub': 'codex', 'claude-sub': 'claude', 'grok-sub': 'grok', 'gemini-sub': 'gemini' };
 const alias = aliases[id];
 return alias && alias !== id ? [id, alias] : [id];
}
function buildHubBotAuthStartBody(provider) {
 return { provider: text(provider).trim() };
}
function hubBotAuthFlowFromResponse(res, provider) {
 const source = hubBotPlainObject(res) || {};
 const unwrapped = hubBotPlainObject(source.flow) || hubBotPlainObject(source.active_auth_flow) || hubBotConfigFromResponse(source);
 const src = hubBotPlainObject(unwrapped.active_auth_flow) || hubBotPlainObject(unwrapped.flow) || unwrapped;
 // Canonical broker shape uses `phase`; legacy shapes use `status`. Keep both in sync so
 // pollers stop as soon as the flow reaches a terminal phase.
 const phase = text(src.phase || src.status).trim() || 'waiting';
 return {
  ...src,
  provider: text(src.provider || provider).trim(),
  flow_id: text(src.flow_id || src.flowId || (src.flow && src.flow.id)).trim(),
  status: phase,
  phase,
  authorization_url: text(src.authorization_url || src.verification_uri || src.url).trim(),
  user_code: text(src.user_code || src.code).trim(),
  accepts_code_paste: src.accepts_code_paste === true,
  cli_installed: src.cli_installed === true,
  message: text(src.message).trim(),
 };
}
function hubBotIsTerminalAuthStatus(status) {
 const s = text(status).toLowerCase();
 return s === 'succeeded' || s === 'failed' || s === 'cancelled' || s === 'expired';
}
function hubBotNextTabIndex(current, key, total) {
 if (!Number.isFinite(total) || total <= 0) return 0;
 const cur = Number.isFinite(current) ? Math.max(0, Math.min(total - 1, current)) : 0;
 if (key === 'ArrowRight' || key === 'ArrowDown') return (cur + 1) % total;
 if (key === 'ArrowLeft' || key === 'ArrowUp') return (cur - 1 + total) % total;
 if (key === 'Home') return 0;
 if (key === 'End') return total - 1;
 return cur;
}
function buildHubBotConfigPayload(values = {}, existing = {}) {
 const v = hubBotPlainObject(values) || {};
 const ex = hubBotPlainObject(existing) || {};
 const provider = text(v.provider).trim();
 const baseUrl = text(v.baseUrl).trim();
 const model = text(v.model).trim();
 const apiKey = text(v.apiKey).trim();
 const oauthToken = text(v.oauthToken).trim();
 const oauthBaseUrl = text(v.oauthBaseUrl).trim();
 const oauthModel = text(v.oauthModel).trim();
 const oauthRefreshUrl = text(v.oauthRefreshUrl).trim();
 const oauthRefreshToken = text(v.oauthRefreshToken).trim();
 // Canonical broker contract: any OAuth material means provider=oauth-bearer + auth_type=subscription.
 const isOauth = Boolean(oauthToken || oauthBaseUrl || oauthRefreshUrl);
 const payload = {
  provider: isOauth ? 'oauth-bearer' : provider,
  base_url: isOauth ? (oauthBaseUrl || baseUrl) : baseUrl,
  model: isOauth ? (oauthModel || model) : model,
  confirm_before_action: v.confirmBeforeAction !== false,
  auto_welcome: v.autoWelcome !== false,
  proactive_watchdog: v.proactiveWatchdog !== false,
  stall_threshold_minutes: hubBotClampStallMinutes(v.stallThresholdMinutes),
  system_prompt_extra: text(v.systemPromptExtra).trim(),
  user_timezone: text(v.userTimezone).trim(),
 };
 if (isOauth) {
  payload.auth_type = 'subscription';
  if (oauthToken) payload.oauth_token = oauthToken;
  if (oauthRefreshUrl) payload.oauth_refresh_url = oauthRefreshUrl;
  if (oauthRefreshToken) payload.oauth_refresh_token = oauthRefreshToken;
  if (oauthBaseUrl) payload.oauth_base_url = oauthBaseUrl;
  if (oauthModel) payload.oauth_model = oauthModel;
  return payload;
 }
 if (apiKey) payload.api_key = apiKey;
 if (v.clearApiKey === true) payload.clear_api_key = true;
 if (apiKey || ex.has_api_key === true) payload.auth_type = 'api_key';
 else if (text(ex.auth_type).trim()) payload.auth_type = text(ex.auth_type).trim();
 else payload.auth_type = 'none';
 return payload;
}
function hubBotProviderStatus(cfg, providerId) {
 const src = cfg && typeof cfg === 'object' ? cfg : {};
 const keys = hubBotSubscriptionCliKeys(providerId);
 const buckets = [src.subscription_clis, src.subscriptions, src.cli_status, src.providers].filter(b => hubBotPlainObject(b));
 let raw = null;
 for (const bucket of buckets) {
  for (const key of keys) {
   const candidate = hubBotPlainObject(bucket[key]);
   if (candidate) { raw = candidate; break; }
  }
  if (raw) break;
 }
 if (!raw) {
  for (const key of keys) {
   const candidate = hubBotPlainObject(src[key]);
   if (candidate) { raw = candidate; break; }
  }
 }
 if (!raw || typeof raw !== 'object') return { installed: null, loggedIn: null, label: t('미확인', 'Unknown'), tone: '' };
 const installed = raw.installed === true;
 const loggedIn = raw.logged_in === true || raw.loggedIn === true || text(raw.status) === 'connected';
 let label = text(raw.label).trim();
 if (!label) label = !installed ? t('미설치', 'Not installed') : (loggedIn ? t('설치됨 · 로그인됨', 'Installed · signed in') : t('로그인 필요', 'Sign-in required'));
 return { installed, loggedIn, label, tone: !installed ? 'is-off' : (loggedIn ? 'is-ok' : 'is-warn') };
}
function hubBotSettingsSummaryText(cfg, hb) {
 const src = cfg && typeof cfg === 'object' ? cfg : {};
 const snap = hb || null;
 const mode = text(src.mode || (snap && snap.mode)).trim();
 const provider = text(src.provider || (snap && snap.provider)).trim();
 const model = text(src.model || (snap && snap.model)).trim();
 const brain = [provider, model].filter(Boolean).join('/');
 if (mode === 'autonomous') return t('현재: AI 자율 운영', 'Current: AI autonomous') + (brain ? ' · ' + brain : '');
 return t('현재: 1단계 기본 모드', 'Current: Stage 1 basic mode') + (brain ? ' · ' + brain : '');
}
// --- HubBot decision model helpers (3-stage off/shadow/on) ---
const HUBBOT_DECISION_MODES = Object.freeze(['off', 'shadow', 'on']);
const HUBBOT_DECISION_DEFAULT_THRESHOLD = 0.7;
const HUBBOT_DECISION_PROVIDER_FALLBACK = Object.freeze([
 { id: 'jev-typesafe', label: 'TypeSafe Jev (Direct · System One)', baseUrl: 'https://api.typesafe.ai/v1/systemone', model: 'jev-1.13.0', needsKey: true, descKo: '출력 토큰 0 · 네이티브 디시전', descEn: 'Zero output tokens · native decision' },
 { id: 'jev-openrouter', label: 'TypeSafe Jev (typesafe/jev-1.14)', baseUrl: 'https://openrouter.ai/api/alpha/decisions', model: 'typesafe/jev-1.14', needsKey: true, descKo: '출력 토큰 0 · 네이티브 디시전', descEn: 'Zero output tokens · native decision' },
 { id: 'google-decision', label: 'Google Gemini Decision 1', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/decisions', model: 'gemini-decision-1', needsKey: true, descKo: '출력 토큰 0 · 네이티브 디시전', descEn: 'Zero output tokens · native decision' },
 { id: 'google-flash-lite', label: 'Google Gemini Flash-Lite', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash-lite', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'openai-nano', label: 'OpenAI GPT-5 nano', baseUrl: 'https://api.openai.com/v1', model: 'gpt-5-nano', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'anthropic-haiku', label: 'Anthropic Claude Haiku', baseUrl: 'https://api.anthropic.com', model: 'claude-haiku-4-5', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'zai-flash', label: 'Z.AI GLM Flash', baseUrl: 'https://api.z.ai/api/coding/paas/v4', model: 'glm-5.3-flash', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'ocx-proxy', label: 'OpenCodex 게이트웨이 (ocx)', baseUrl: 'http://127.0.0.1:8080/v1', model: 'google/gemini-decision-1', needsKey: false, descKo: '출력 토큰 0 · 로컬 게이트웨이', descEn: 'Zero output tokens · local gateway' },
 { id: 'local-ollaya', label: '로컬 Ollaya (System-1)', baseUrl: 'http://127.0.0.1:11435/v1/systemone', model: 'laya:multilingual', needsKey: false, descKo: '출력 토큰 0 · 로컬 System-1 (Laya/Decima/Largha)', descEn: 'Zero output tokens · local System-1 (Ollaya)' },
 { id: 'local-ollama', label: '로컬 Ollama (/v1/systemone)', baseUrl: 'http://127.0.0.1:11434/v1/systemone', model: 'tev1:0.8b', needsKey: false, descKo: '출력 토큰 0 · 로컬 Ollama /v1/systemone', descEn: 'Zero output tokens · local Ollama /v1/systemone' },
 { id: 'custom-openai', label: '직접 입력 (OpenAI 호환)', baseUrl: '', model: '', needsKey: false, descKo: '직접 설정', descEn: 'Custom setup' },
]);
// Per-provider System-1 model catalogs (fallback only; the hub server owns recommended_models).
const HUBBOT_DECISION_LOCAL_MODELS = Object.freeze({
 'local-ollaya': Object.freeze([
  { model: 'laya:multilingual', label: 'Laya Multilingual 322M · 한국어/다국어 기본', size: '~680MB' },
  { model: 'decima:agent', label: 'Decima Agent 321M · 에이전트 의사결정', size: '~1.3GB' },
  { model: 'largha', label: 'Largha 144M · 초경량 CPU', size: '~330MB' },
  { model: 'decima:small', label: 'Decima Small 122M · 초경량 다국어', size: '~500MB' },
  { model: 'winnow:e4b', label: 'Winnow E4B · 고정확도(GPU/Apple Silicon)', size: '~4.5GB' },
  { model: 'clef', label: 'Clef-Flash 9B · Cloudflare(GPU)', size: '~5.8GB' },
 ]),
 'local-ollama': Object.freeze([
  { model: 'tev1:0.8b', label: 'Tev1 0.8B · 초경량 라우팅', size: '~600MB' },
  { model: 'tev1:4b', label: 'Tev1 4B · 균형 라우팅', size: '~2.6GB' },
  { model: 'pplx-decider:flash', label: 'Perplexity Decider Flash 4B · 고정확도', size: '~2.6GB' },
  { model: 'd1-omni', label: 'Liquid d1-omni 600M · 경량 보정', size: '~500MB' },
  { model: 'nimble', label: 'Nimble 9B · Bespoke(GPU)', size: '~5.5GB' },
  { model: 'clef-flash', label: 'Clef-Flash 9B · Cloudflare(GPU)', size: '~5.8GB' },
 ]),
});
function isHubBotLocalDecisionProvider(providerId) {
 const id = text(providerId).trim().toLowerCase();
 return id === 'local-ollaya' || id === 'local-ollama';
}
function hubBotDecisionLocalProviderId(providerId) {
 const id = text(providerId).trim().toLowerCase();
 return isHubBotLocalDecisionProvider(id) ? id : '';
}
function hubBotDecisionLocalModelCatalog(providerId) {
 const pid = hubBotDecisionLocalProviderId(providerId);
 const list = pid ? HUBBOT_DECISION_LOCAL_MODELS[pid] : null;
 if (!Array.isArray(list)) return [];
 return list.map(entry => ({ ...entry }));
}
function hubBotDecisionPick() {
 for (let i = 0; i < arguments.length; i += 1) {
  const value = arguments[i];
  if (value !== undefined && value !== null) return value;
 }
 return undefined;
}
function hubBotDecisionLocalModelEntry(raw) {
 if (typeof raw === 'string') {
  const id = text(raw).trim();
  return id ? { model: id, label: id, size: '' } : null;
 }
 const obj = hubBotPlainObject(raw);
 if (!obj) return null;
 const id = text(hubBotDecisionPick(obj.id, obj.model, obj.name, obj.tag)).trim();
 if (!id) return null;
 return {
  model: id,
  label: text(hubBotDecisionPick(obj.label, obj.title, obj.description)).trim() || id,
  size: text(hubBotDecisionPick(obj.size_hint, obj.size, obj.download_size)).trim(),
 };
}
function hubBotDecisionLocalModelName(value) {
 return text(value).trim().toLowerCase().replace(/:latest$/, '');
}
function hubBotDecisionLocalModelMatches(installedName, wantedName) {
 const left = hubBotDecisionLocalModelName(installedName);
 const right = hubBotDecisionLocalModelName(wantedName);
 return Boolean(left) && Boolean(right) && left === right;
}
function hubBotDecisionMode(value, legacyEnabled) {
 const raw = text(value).trim().toLowerCase();
 if (HUBBOT_DECISION_MODES.indexOf(raw) >= 0) return raw;
 return legacyEnabled === true ? 'on' : 'off';
}
function hubBotDecisionModeFromConfig(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 return hubBotDecisionMode(src.decision_mode, src.decision_enabled === true);
}
function hubBotDecisionEnabledForMode(mode) {
 return hubBotDecisionMode(mode) !== 'off';
}
function hubBotDecisionModeLabel(mode) {
 const m = hubBotDecisionMode(mode);
 if (m === 'shadow') return t('관찰 모드', 'Shadow');
 if (m === 'on') return t('적용', 'On');
 return t('끄기', 'Off');
}
function hubBotDecisionProviderEntry(raw) {
 const src = hubBotPlainObject(raw);
 if (!src) return null;
 const id = text(src.id || src.provider).trim();
 if (!id) return null;
 const fallback = HUBBOT_DECISION_PROVIDER_FALLBACK.find(entry => entry.id === id);
 const fb = fallback || { baseUrl: '', model: '', needsKey: src.needs_key !== false, descKo: '직접 설정', descEn: 'Custom setup' };
 return {
  id,
  label: text(src.label || src.name).trim() || (fallback ? fallback.label : id),
  baseUrl: text(src.default_base_url || src.base_url).trim() || fb.baseUrl,
  model: text(src.default_model || src.model).trim() || fb.model,
  needsKey: src.needs_key === undefined ? fb.needsKey : src.needs_key !== false,
  descKo: text(src.description).trim() || fb.descKo,
  descEn: text(src.description_en).trim() || fb.descEn,
 };
}
function hubBotDecisionProviderCatalog(config) {
 const src = hubBotPlainObject(config) || {};
 const raw = Array.isArray(src.decision_providers) ? src.decision_providers : [];
 const catalog = [];
 for (const entry of raw) {
  const normalized = hubBotDecisionProviderEntry(entry);
  if (normalized) catalog.push(normalized);
 }
 if (catalog.length) return catalog;
 return HUBBOT_DECISION_PROVIDER_FALLBACK.map(entry => ({ ...entry }));
}
function hubBotDecisionProviderDefaultsFor(config, providerId) {
 const id = text(providerId).trim();
 const found = hubBotDecisionProviderCatalog(config).find(entry => entry.id === id);
 if (found) return found;
 const fallback = HUBBOT_DECISION_PROVIDER_FALLBACK.find(entry => entry.id === id);
 if (fallback) return { ...fallback };
 return { id, label: id || 'none', baseUrl: '', model: '', needsKey: true, descKo: '직접 설정', descEn: 'Custom setup' };
}
function hubBotDecisionProviderNeedsKey(config, providerId) {
 return hubBotDecisionProviderDefaultsFor(config, providerId).needsKey !== false;
}
function hubBotDecisionProviderDescription(config, providerId) {
 const def = hubBotDecisionProviderDefaultsFor(config, providerId);
 return t(def.descKo, def.descEn);
}
function hubBotDecisionThreshold(value) {
 const raw = text(value).trim();
 const num = raw === '' ? NaN : Number(raw);
 const base = Number.isFinite(num) ? num : HUBBOT_DECISION_DEFAULT_THRESHOLD;
 const clamped = Math.min(0.95, Math.max(0.4, base));
 return Math.round(clamped * 100) / 100;
}
function hubBotDecisionStats(raw) {
 const src = hubBotPlainObject(raw) || {};
 const latency = Number(src.avg_latency_ms);
 return {
  total_calls: hubBotCount(src.total_calls),
  fast_path_hits: hubBotCount(src.fast_path_hits),
  compressed_llm_hits: hubBotCount(src.compressed_llm_hits),
  shadow_calls: hubBotCount(src.shadow_calls),
  local_skips: hubBotCount(src.local_skips),
  abstains: hubBotCount(src.abstains),
  fallbacks: hubBotCount(src.fallbacks),
  avg_latency_ms: Number.isFinite(latency) && latency > 0 ? Math.round(latency) : 0,
  estimated_tokens_saved: hubBotCount(src.estimated_tokens_saved),
 };
}
function hubBotDecisionStatsText(raw) {
 const stats = hubBotDecisionStats(raw);
 if (!stats.total_calls) return t('아직 사용 기록이 없습니다. 관찰 모드로 켜면 속도·절감을 측정합니다.', 'No usage yet. Switch to shadow mode to measure speed and savings.');
 return [
  t('호출 ' + stats.total_calls, stats.total_calls + ' calls'),
  t('즉시 응답 ' + stats.fast_path_hits, stats.fast_path_hits + ' fast'),
  t('관찰 ' + stats.shadow_calls, stats.shadow_calls + ' shadow'),
  t('평균 ' + stats.avg_latency_ms + 'ms', 'avg ' + stats.avg_latency_ms + 'ms'),
  t('절감 토큰 ' + stats.estimated_tokens_saved, stats.estimated_tokens_saved + ' tokens saved'),
 ].join(' · ');
}
function hubBotDecisionStatsItems(raw) {
 const stats = hubBotDecisionStats(raw);
 const items = [
  { label: t('호출', 'Calls'), value: stats.total_calls },
  { label: t('즉시 응답', 'Fast'), value: stats.fast_path_hits },
  { label: t('관찰', 'Shadow'), value: stats.shadow_calls },
  { label: t('평균 응답', 'Avg'), value: stats.avg_latency_ms + 'ms' },
  { label: t('절감 토큰', 'Saved'), value: stats.estimated_tokens_saved },
 ];
 if (stats.local_skips) items.push({ label: t('로컬 생략', 'Local skips'), value: stats.local_skips });
 if (stats.abstains) items.push({ label: t('보류', 'Abstains'), value: stats.abstains });
 if (stats.fallbacks) items.push({ label: t('폴백', 'Fallbacks'), value: stats.fallbacks });
 return items;
}
function hubBotDecisionTestSummary(res) {
 const src = hubBotPlainObject(res) || {};
 const verdict = text(src.verdict || src.decision || src.label).trim();
 const prob = Number(src.local_prob != null ? src.local_prob : src.confidence);
 const latency = Number(src.latency_ms != null ? src.latency_ms : src.latencyMs);
 const parts = [];
 if (verdict) parts.push(t('판정: ', 'Verdict: ') + verdict);
 if (Number.isFinite(prob)) parts.push(t('확신도 ', 'Confidence ') + prob.toFixed(2));
 if (Number.isFinite(latency) && latency >= 0) parts.push(t('응답 ', 'Latency ') + Math.round(latency) + 'ms');
 const message = text(src.message || src.detail || src.error).trim();
 if (message) parts.push(message);
 return parts.length ? parts.join(' · ') : t('디시전 테스트 결과를 받았습니다.', 'Decision test returned.');
}
function hubBotDecisionTestFailed(res) {
 const src = hubBotPlainObject(res) || {};
 if (src.ok === false || src.success === false) return true;
 return Boolean(text(src.error).trim());
}
function hubBotDecisionModelSpec(model, providerId) {
 const id = text(model).trim();
 const scopes = [];
 if (providerId) scopes.push(hubBotDecisionLocalModelCatalog(providerId));
 for (const pid of Object.keys(HUBBOT_DECISION_LOCAL_MODELS)) scopes.push(hubBotDecisionLocalModelCatalog(pid));
 for (const list of scopes) {
  const found = list.find(entry => entry.model === id);
  if (found) return { ...found };
 }
 return { model: id, label: id || t('로컬 모델', 'local model'), size: t('크기 미확인', 'size unknown') };
}
function hubBotDecisionInstallConfirmText(model, providerId) {
 const spec = hubBotDecisionModelSpec(model, providerId);
 const label = text(spec.label).trim() || spec.model;
 const size = text(spec.size).trim();
 return t(label + (size ? ' (' + size + ')' : '') + ' 로컬 모델을 서버에 다운로드·설치할까요?', 'Download and install ' + label + (size ? ' (' + size + ')' : '') + ' on the server now?');
}
function hubBotDecisionInstallBody(model, providerId) {
 const body = { model: text(model).trim(), confirmed: true };
 const pid = text(providerId).trim();
 if (pid) body.provider = pid;
 return body;
}
function hubBotDecisionLocalStatus(raw, providerId) {
 const src = hubBotPlainObject(raw) || {};
 const installed = hubBotDecisionPick(src.runtime_installed, src.ollama_installed, src.installed, src.available) === true;
 const runningRaw = hubBotDecisionPick(src.runtime_running, src.ollama_running, src.running);
 const running = runningRaw === true || (installed && runningRaw !== false);
 const listRaw = hubBotDecisionPick(src.installed_models, src.models);
 const models = [];
 for (const entry of Array.isArray(listRaw) ? listRaw : []) {
  const parsed = hubBotDecisionLocalModelEntry(entry);
  if (parsed && models.indexOf(parsed.model) < 0) models.push(parsed.model);
 }
 const recommended = [];
 for (const entry of Array.isArray(src.recommended_models) ? src.recommended_models : []) {
  const parsed = hubBotDecisionLocalModelEntry(entry);
  if (parsed && !recommended.some(existing => hubBotDecisionLocalModelMatches(existing.model, parsed.model))) recommended.push(parsed);
 }
 if (!recommended.length) {
  for (const spec of hubBotDecisionLocalModelCatalog(providerId)) recommended.push({ ...spec });
 }
 const label = installed ? (running ? t('설치됨 · 실행 중', 'Installed · running') : t('설치됨', 'Installed')) : t('미설치', 'Not installed');
 return { installed, running, models, recommended, label, tone: installed ? 'is-ok' : 'is-off' };
}
function hubBotDecisionLocalModelInstalled(raw, model, providerId) {
 const wanted = text(model).trim();
 if (!wanted) return false;
 return hubBotDecisionLocalStatus(raw, providerId).models.some(entry => hubBotDecisionLocalModelMatches(entry, wanted));
}
function buildHubBotDecisionPayload(values = {}) {
 const v = hubBotPlainObject(values) || {};
 const mode = hubBotDecisionMode(v.mode, v.enabled === true);
 const payload = {
  decision_mode: mode,
  decision_enabled: mode !== 'off',
  decision_provider: text(v.provider).trim() || 'none',
  decision_model: text(v.model).trim(),
  decision_base_url: text(v.baseUrl).trim(),
  decision_confidence_threshold: hubBotDecisionThreshold(v.threshold),
 };
 const apiKey = text(v.apiKey).trim();
 if (apiKey) payload.decision_api_key = apiKey;
 if (v.clearApiKey === true) payload.clear_decision_api_key = true;
 return payload;
}
// --- HubBot ops helpers (briefing / shared rules / missions) ---
const HUBBOT_MEMORY_SCOPES = Object.freeze(['global', 'tasks', 'bots']);
const HUBBOT_MISSION_STATUS_ALIASES = Object.freeze({
 draft: 'draft', planned: 'draft', pending: 'draft', queued: 'draft',
 running: 'running', in_progress: 'running', started: 'running', active: 'running',
 done: 'done', completed: 'done', complete: 'done', finished: 'done', succeeded: 'done',
 cancelled: 'cancelled', canceled: 'cancelled', aborted: 'cancelled', stopped: 'cancelled',
});
function hubBotCount(value) {
 const n = Number(value);
 return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}
function hubBotClampStallMinutes(value) {
 const n = Number(value);
 if (!Number.isFinite(n) || n <= 0) return 15;
 return Math.min(240, Math.max(5, Math.round(n)));
}
function hubBotWatchdogEnabled(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 return src.proactive_watchdog !== false && src.proactiveWatchdog !== false;
}
function hubBotNeedsCount(hb) {
 const src = hubBotPlainObject(hb) || {};
 return hubBotCount(src.needs_you_count);
}
function normalizeHubBotBriefing(raw) {
 const outer = hubBotPlainObject(raw) || {};
 const src = hubBotPlainObject(outer.briefing) || outer;
 const approvalsRaw = Array.isArray(src.pending_approvals)
  ? src.pending_approvals
  : (Array.isArray(src.pending_approval_items) ? src.pending_approval_items : []);
 const pendingApprovals = approvalsRaw.length || hubBotCount(src.pending_approvals);
 const stalledRaw = Array.isArray(src.stalled_tasks)
  ? src.stalled_tasks
  : (Array.isArray(src.stalled_task_items) ? src.stalled_task_items : []);
 const stalledTasks = stalledRaw.length || hubBotCount(src.stalled_tasks);
 const degradedBots = Array.isArray(src.degraded_bots) ? src.degraded_bots.length : hubBotCount(src.degraded_bots);
 const unansweredRooms = Array.isArray(src.unanswered_rooms) ? src.unanswered_rooms.length : hubBotCount(src.unanswered_rooms);
 const approvalItems = approvalsRaw.map(item => {
  const obj = hubBotPlainObject(item) || {};
  return {
   id: text(obj.id || obj.approval_id).trim(),
   title: text(obj.title || obj.label || obj.summary).trim(),
   peer_id: text(obj.peer_id || obj.requester_id).trim(),
   peer_name: text(obj.peer_name || obj.requester_name).trim(),
   requester_id: text(obj.requester_id).trim(),
   room_id: text(obj.room_id || obj.source_room_id).trim(),
   source_room_id: text(obj.source_room_id).trim(),
  };
 });
 const stalledItems = stalledRaw.map(item => {
  const obj = hubBotPlainObject(item) || {};
  const idNum = Number(obj.id != null ? obj.id : obj.task_id);
  const idVal = Number.isFinite(idNum) && idNum > 0 ? idNum : text(obj.id || obj.task_id).trim();
  const rawAssignees = Array.isArray(obj.assignee_names)
   ? obj.assignee_names
   : (Array.isArray(obj.assignees) ? obj.assignees : (obj.assignee_name ? [obj.assignee_name] : []));
  const assigneeNames = rawAssignees.map(a => text(a).trim()).filter(Boolean);
  return {
   id: idVal,
   title: text(obj.title || obj.label || obj.summary).trim(),
   room_id: text(obj.room_id || obj.source_room_id).trim(),
   assignee_names: assigneeNames,
   idle_minutes: hubBotCount(obj.idle_minutes != null ? obj.idle_minutes : obj.stalled_minutes),
  };
 });
 return {
  generated_at: text(src.generated_at).trim(),
  needs_you_count: hubBotCount(src.needs_you_count),
  summary: text(src.summary).trim(),
  pending_approvals: pendingApprovals,
  stalled_tasks: stalledTasks,
  degraded_bots: degradedBots,
  unanswered_rooms: unansweredRooms,
  idle_bots: hubBotCount(src.idle_bots),
  ops_watch_count: hubBotCount(src.ops_watch_count) || (stalledTasks + degradedBots + unansweredRooms),
  pending_approval_items: approvalItems,
  stalled_task_items: stalledItems,
 };
}
function normalizeHubBotMemory(raw, fallbackId = '') {
 const src = hubBotPlainObject(raw) || {};
 const scopeRaw = text(src.scope).trim().toLowerCase();
 return {
  id: text(src.id || src.memory_id || src.memoryId || fallbackId).trim(),
  title: text(src.title || src.name).trim(),
  rule: text(src.rule || src.content || src.text).trim(),
  scope: HUBBOT_MEMORY_SCOPES.indexOf(scopeRaw) >= 0 ? scopeRaw : 'global',
  active: src.active !== false && src.enabled !== false,
  created_at: text(src.created_at || src.createdAt).trim(),
 };
}
function hubBotMemoryList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.memories) ? src.memories : (Array.isArray(src.items) ? src.items : (Array.isArray(src.data) ? src.data : []))) : []);
 return list.map((m, i) => normalizeHubBotMemory(m, 'mem-' + i)).filter(m => m.id || m.title || m.rule);
}
function normalizeHubBotMissionStep(raw, idx = 0) {
 const src = hubBotPlainObject(raw) || {};
 return {
  id: text(src.id || src.step_id || ('step-' + idx)).trim(),
  title: text(src.title || src.goal || src.summary || src.label).trim(),
  bot_id: text(src.bot_id || src.bot || src.assignee || src.owner || src.bot_name).trim(),
  status: text(src.status).trim().toLowerCase(),
 };
}
function normalizeHubBotMissionStatus(value) {
 const key = text(value).trim().toLowerCase();
 return HUBBOT_MISSION_STATUS_ALIASES[key] || 'draft';
}
function normalizeHubBotMission(raw, fallbackId = '') {
 const src = hubBotPlainObject(raw) || {};
 const stepsRaw = Array.isArray(src.steps) ? src.steps : (Array.isArray(src.plan) ? src.plan : (Array.isArray(src.tasks) ? src.tasks : []));
 const steps = stepsRaw.map(normalizeHubBotMissionStep);
 const doneFromSteps = steps.filter(s => s.status === 'done' || s.status === 'completed' || s.status === 'succeeded').length;
 const total = hubBotCount(src.total_steps || src.total_count || src.step_count) || steps.length;
 const done = Math.min(total || doneFromSteps, hubBotCount(src.done_steps || src.done_count) || doneFromSteps);
 return {
  id: text(src.id || src.mission_id || fallbackId).trim(),
  goal: text(src.goal || src.title || src.objective).trim(),
  status: normalizeHubBotMissionStatus(src.status),
  steps,
  done_count: done,
  total_count: total,
  created_at: text(src.created_at || src.createdAt).trim(),
 };
}
function hubBotMissionList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.missions) ? src.missions : (Array.isArray(src.items) ? src.items : (Array.isArray(src.data) ? src.data : []))) : []);
 return list.map((m, i) => normalizeHubBotMission(m, 'mission-' + i)).filter(m => m.id || m.goal);
}
function hubBotMissionStatusLabel(status) {
 const st = normalizeHubBotMissionStatus(status);
 if (st === 'running') return t('진행 중', 'Running');
 if (st === 'done') return t('완료', 'Done');
 if (st === 'cancelled') return t('취소됨', 'Cancelled');
 return t('초안', 'Draft');
}
function hubBotMemoryScopeLabel(scope) {
 const sc = HUBBOT_MEMORY_SCOPES.indexOf(text(scope).trim().toLowerCase()) >= 0 ? text(scope).trim().toLowerCase() : 'global';
 if (sc === 'tasks') return t('업무', 'Tasks');
 if (sc === 'bots') return t('봇', 'Bots');
 return t('전체', 'Global');
}
function hubBotBriefingSummaryText(briefing) {
 const b = normalizeHubBotBriefing(briefing);
 const parts = [];
 if (b.pending_approvals) parts.push(t('승인 대기 ' + b.pending_approvals, b.pending_approvals + ' approvals'));
 if (b.stalled_tasks) parts.push(t('멈춘 업무 ' + b.stalled_tasks, b.stalled_tasks + ' stalled'));
 if (b.degraded_bots) parts.push(t('연결 끊김 ' + b.degraded_bots, b.degraded_bots + ' degraded'));
 if (b.unanswered_rooms) parts.push(t('답장 대기 방 ' + b.unanswered_rooms, b.unanswered_rooms + ' unanswered'));
 if (parts.length) return parts.join(' · ');
 if (b.summary) return b.summary;
 return t('모든 봇 정상', 'All bots healthy');
}
function hubBotSkillLicensePill(license) {
 const value = text(license).trim();
 return value || t('내장', 'Built-in');
}
function normalizeHubBotSkill(raw, idx = 0) {
 const src = hubBotPlainObject(raw) || {};
 const id = text(src.id || src.skill_id || ('skill-' + idx)).trim();
 return {
  id,
  name: text(src.name || src.title || id).trim(),
  category: text(src.category).trim(),
  license: hubBotSkillLicensePill(src.license),
  source_url: text(src.source_url || src.sourceUrl).trim(),
  summary: text(src.summary || src.description).trim(),
  enabled: src.enabled !== false,
 };
}
function hubBotSkillList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.skills) ? src.skills : (Array.isArray(src.items) ? src.items : [])) : []);
 return list.map(normalizeHubBotSkill).filter(s => Boolean(s.id));
}
function hubBotEnabledSkillIds(res, fallback = []) {
 const src = hubBotPlainObject(res);
 const raw = Array.isArray(res) ? res : (src && Array.isArray(src.enabled_skills) ? src.enabled_skills : (src && Array.isArray(src.enabled) ? src.enabled : null));
 if (!raw) {
  const skills = hubBotSkillList(res);
  if (skills.length) return skills.filter(s => s.enabled).map(s => s.id);
  return Array.isArray(fallback) ? fallback.filter(v => typeof v === 'string').map(v => v.trim()).filter((id, idx, list) => Boolean(id) && list.indexOf(id) === idx) : [];
 }
 const ids = [];
 for (const value of raw) {
  if (typeof value !== 'string') continue;
  const id = value.trim();
  if (id && ids.indexOf(id) < 0) ids.push(id);
 }
 return ids;
}
const HUBBOT_EVOLUTION_STATUSES = Object.freeze(['proposed', 'accepted', 'rejected', 'pruned']);
function normalizeHubBotEvolutionStatus(value) {
 const key = text(value).trim().toLowerCase();
 return HUBBOT_EVOLUTION_STATUSES.indexOf(key) >= 0 ? key : 'proposed';
}
function normalizeHubBotEvolution(raw, idx = 0) {
 const src = hubBotPlainObject(raw) || {};
 const readScore = value => (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) ? null : Number(value);
 const target = Number(src.target_memory_id);
 return {
  id: text(src.id || src.evolution_id || ('evolution-' + idx)).trim(),
  component: text(src.component).trim(),
  hypothesis: text(src.hypothesis).trim(),
  hypothesis_hash: text(src.hypothesis_hash || src.hash).trim(),
  diff_summary: text(src.diff_summary || src.diff).trim(),
  evidence: text(src.evidence).trim(),
  score_before: readScore(src.score_before),
  score_after: readScore(src.score_after),
  status: normalizeHubBotEvolutionStatus(src.status),
  critic_note: text(src.critic_note).trim(),
  target_memory_id: Number.isFinite(target) && target > 0 ? target : null,
  created_at: text(src.created_at).trim(),
  decided_at: text(src.decided_at).trim(),
 };
}
function hubBotEvolutionList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.evolutions) ? src.evolutions : (Array.isArray(src.items) ? src.items : [])) : []);
 return list.map(normalizeHubBotEvolution).filter(e => Boolean(e.id));
}
function hubBotEvolutionStatusLabel(status) {
 const st = normalizeHubBotEvolutionStatus(status);
 if (st === 'accepted') return t('승인됨', 'Accepted');
 if (st === 'rejected') return t('거절됨', 'Rejected');
 if (st === 'pruned') return t('정리됨', 'Pruned');
 return t('제안', 'Proposed');
}
function hubBotDreamSummaryText(dream) {
 const src = hubBotPlainObject(dream) || {};
 const msg = hubBotCount(src.scanned_messages);
 const tasks = hubBotCount(src.scanned_tasks);
 const approvals = hubBotCount(src.scanned_approvals);
 const memories = hubBotCount(src.scanned_memories);
 const duplicates = hubBotCount(src.duplicates_found);
 const merged = hubBotCount(src.merged_count);
 const contradictions = hubBotCount(src.contradictions_found);
 const stale = hubBotCount(src.stale_rules);
 const patterns = hubBotCount(src.patterns_extracted);
 const dryRun = src.dry_run === true;
 return [
  t('스캔 메시지 ' + msg + ' · 업무 ' + tasks + ' · 승인 ' + approvals + ' · 기억 ' + memories, 'Scanned ' + msg + ' messages · ' + tasks + ' tasks · ' + approvals + ' approvals · ' + memories + ' memories'),
  t('중복 ' + duplicates + (dryRun ? ' (예정)' : ' (' + merged + '건 병합)'), 'Duplicates ' + duplicates + (dryRun ? ' (planned)' : ' (' + merged + ' merged)')),
  t('모순 ' + contradictions + ' · 노후 ' + stale + ' · 반복 패턴 ' + patterns, 'Contradictions ' + contradictions + ' · stale ' + stale + ' · patterns ' + patterns),
 ].join(' · ');
}
// --- HubBot UI helpers (end) ---

let hubBotConfigCache = null;
let hubBotAuthFlow = null;
let hubBotAuthTimer = null;
let hubBotSettingsReturnFocus = null;
let hubBotWelcomeAttempted = false;
const HUBBOT_TAB_IDS = ['hubbotTabSub', 'hubbotTabKey', 'hubbotTabOps', 'hubbotTabMemories', 'hubbotTabMissions'];
HUBBOT_TAB_IDS.push('hubbotTabRoutines');
HUBBOT_TAB_IDS.push('hubbotTabJobs');
const HUBBOT_PANEL_IDS = ['hubbotPanelSub', 'hubbotPanelKey', 'hubbotPanelOps', 'hubbotPanelMemories', 'hubbotPanelMissions'];
HUBBOT_PANEL_IDS.push('hubbotPanelRoutines');
HUBBOT_PANEL_IDS.push('hubbotPanelJobs');

function hubBotSnapshot() {
 const fromDisplayed = displayed && displayed.hubbot ? displayed.hubbot : null;
 if (fromDisplayed) return normalizeHubBotSnapshot(fromDisplayed);
 const fromLatest = latest && latest.hubbot ? latest.hubbot : null;
 return normalizeHubBotSnapshot(fromLatest);
}
function isHubBotRoom(roomId = activeRoomId) {
 return Boolean(hubBotSnapshot()) && text(roomId) === HUBBOT_ROOM_ID;
}
function renderHubBotChips(chips, hb) {
 if (!chips || !hb) return;
 const modeChip = el('span','ktm-chip ktm-hubbot-chip');
 const modeDot = el('i');
 modeDot.style.background = hb.mode === 'autonomous' ? 'var(--teal)' : 'var(--soft)';
 modeChip.append(modeDot, document.createTextNode(hubBotModeStatusLine(hb)));
 chips.append(modeChip);
 const actChip = el('span','ktm-chip' + (hb.activity === 'working' ? '' : ' off'));
 const actDot = el('i');
 actDot.style.background = hb.activity === 'working' ? 'var(--cyan)' : (hb.online ? 'var(--live-dot)' : 'var(--dead-dot)');
 actChip.append(actDot, document.createTextNode(hubBotActivityLine(hb)));
 chips.append(actChip);
}
function applyHubBotHeaderVisibility(hb) {
 if (hb) {
  for (const id of ['ktmInviteBtn','ktmSplitTopicBtn','ktmMuteBtn','ktmNotifyBtn','ktmSummarizeBtn','ktmDeleteRoomBtn']) {
   const b = $(id);
   if (b) b.hidden = true;
  }
  // Voice calls are callable only while HubBot runs in autonomous AI mode.
  const callBtn = $('ktmCallBtn');
  if (callBtn) callBtn.hidden = hb.mode !== 'autonomous';
 }
 const btn = $('ktmHubBotSettingsBtn');
 if (!btn) return;
 btn.hidden = !hb;
 const title = hb ? t('허브봇 AI 두뇌 · 구독 인증 · API 키 설정','HubBot AI brain · subscription & API key settings') : t('허브봇 AI 두뇌 설정','HubBot AI brain settings');
 btn.setAttribute('aria-label', title);
 btn.title = title;
 setKubBtnLabel(btn, t('AI 두뇌 설정','AI Brain Settings'));
}
function hubBotPeer(hb) {
 if (!hb) return null;
 const optimistic = typeof hubBotOptimisticWorking === 'function' ? hubBotOptimisticWorking() : null;
 const useOptimistic = Boolean(optimistic && hb.activity !== 'working');
 const peer = {
  id: 'hubbot',
  alias: hb.display_name,
  alias_custom: true,
  name: hb.display_name,
  display_name: hb.display_name,
  kind: 'hubbot',
  role: 'hubbot',
  status: hb.online === false ? 'offline' : 'online',
  activity: useOptimistic ? optimistic.activity : hb.activity,
  activity_detail: useOptimistic ? optimistic.activity_detail : hb.activity_detail,
  activity_updated_at: useOptimistic ? optimistic.activity_updated_at : (hb.activity_updated_at || null),
  avatar_character: hb.avatar_id,
  avatar_shape: 'circle',
  avatar_color: hb.avatar_color === 'teal' ? 'mint' : hb.avatar_color,
  muted: false,
 };
 const reason = typeof deriveHubBotPresenceReason === 'function' ? deriveHubBotPresenceReason(hb) : null;
 if (reason) peer.presence_reason = reason;
 return peer;
}
function stopHubBotAuthPolling() {
 if (hubBotAuthTimer != null) {
  clearInterval(hubBotAuthTimer);
  hubBotAuthTimer = null;
 }
}
function setHubBotSettingsStatus(message, kind = 'error') {
 const node = $('hubbotSettingsStatus');
 if (!node) return;
 const msg = text(message);
 node.textContent = msg;
 node.hidden = !msg.trim();
 node.classList.toggle('error', kind === 'error');
 node.classList.toggle('success', kind === 'success');
}
function setHubBotAuthStatus(message, kind = 'error') {
 const node = $('hubbotAuthStatus');
 if (!node) return;
 const msg = text(message);
 node.textContent = msg;
 node.hidden = !msg.trim();
 node.classList.toggle('error', kind === 'error');
 node.classList.toggle('success', kind === 'success');
}
function createHubBotStartButton(extraClass = '') {
 const hb = hubBotSnapshot();
 if (!hb) return null;
 const btn = el('button', 'empty-state-cta' + (extraClass ? ' ' + extraClass : ''));
 btn.type = 'button';
 btn.id = 'hubbotEmptyStartBtn';
 btn.setAttribute('aria-label', t('허브봇과 시작하기', 'Start with HubBot'));
 btn.append(createKubaiIcon('bot', { size: 'sm' }), el('span', 'kub-lbl', t('허브봇과 시작하기', 'Start with HubBot')));
 btn.addEventListener('click', () => openHubBotRoom());
 return btn;
}
function openHubBotRoom() {
 if (!hubBotSnapshot()) return;
 openMessengerRoom(HUBBOT_ROOM_ID);
 void maybeSeedHubBotWelcome();
}
async function maybeSeedHubBotWelcome() {
 const hb = hubBotSnapshot();
 if (!hb || hb.auto_welcome === false) return;
 if (hubBotWelcomeAttempted) return;
 const cached = roomHistoryCache.get(HUBBOT_ROOM_ID);
 if (Array.isArray(cached) && cached.length) return;
 hubBotWelcomeAttempted = true;
 try {
  await api('/api/hubbot/welcome', { method: 'POST', body: JSON.stringify({ room_id: HUBBOT_ROOM_ID }) });
  await refresh();
  if (activeRoomId === HUBBOT_ROOM_ID) renderMessenger(true);
 } catch {
  hubBotWelcomeAttempted = false;
 }
}
function ensureHubBotMenuButton() {
 let btn = $('hubbotSettingsMenuBtn');
 if (btn) return btn;
 const grid = $('telephonyAppBtn') ? $('telephonyAppBtn').parentElement : null;
 if (!grid) return null;
 btn = el('button', 'mob-secondary');
 btn.type = 'button';
 btn.id = 'hubbotSettingsMenuBtn';
 btn.hidden = true;
 btn.setAttribute('aria-haspopup', 'dialog');
 btn.setAttribute('aria-controls', 'hubbotSettingsDialog');
 btn.setAttribute('aria-label', t('허브봇 AI 두뇌 설정', 'HubBot AI brain settings'));
 btn.title = t('허브봇 AI 두뇌 · 구독 인증 · API 키 설정', 'HubBot AI brain · subscription & API key settings');
 btn.append(createKubaiIcon('bot', { size: 'sm' }), el('span', 'btn-lbl kub-lbl', t('AI 두뇌', 'AI Brain')));
 btn.addEventListener('click', () => {
  if (typeof closeMoreToolsMenu === 'function') closeMoreToolsMenu(false);
  void openHubBotSettingsDialog(btn);
 });
 const anchor = $('installAppBtn');
 grid.insertBefore(btn, anchor && anchor.parentElement === grid ? anchor : null);
 return btn;
}
function syncHubBotUi() {
 const hb = hubBotSnapshot();
 const menuBtn = ensureHubBotMenuButton();
 if (menuBtn) menuBtn.hidden = !hb;
 const onboardBtn = $('onboardingHubBotBtn');
 if (onboardBtn) onboardBtn.hidden = !hb;
 const dlg = $('hubbotSettingsDialog');
 if (!hb && dlg && dlg.open) {
  stopHubBotAuthPolling();
  dlg.close();
 }
 if (hb && dlg && dlg.open) renderHubBotSubCards();
}
function activateHubBotTab(tabId, moveFocus = false) {
 const target = HUBBOT_TAB_IDS.includes(tabId) ? tabId : HUBBOT_TAB_IDS[0];
 const idx = HUBBOT_TAB_IDS.indexOf(target);
 for (const id of HUBBOT_TAB_IDS) {
  const tab = $(id);
  if (!tab) continue;
  const selected = id === target;
  tab.setAttribute('aria-selected', String(selected));
  tab.tabIndex = selected ? 0 : -1;
 }
 for (const id of HUBBOT_PANEL_IDS) {
  const panel = $(id);
  if (panel) panel.hidden = id !== HUBBOT_PANEL_IDS[idx];
 }
 if (moveFocus) {
  const tab = $(target);
  if (tab && typeof tab.focus === 'function') tab.focus();
 }
 if (target === 'hubbotTabOps') void loadHubBotSkills();
 if (target === 'hubbotTabMemories') { void loadHubBotDreamHistory(); void loadHubBotEvolutions(); }
 if (target === 'hubbotTabRoutines') void loadHubBotRoutines();
 if (target === 'hubbotTabJobs') void loadHubBotJobs(true);
}
async function loadHubBotConfig(force = false) {
 if (hubBotConfigCache && !force) return hubBotConfigCache;
 const res = await api('/api/hubbot/config');
 hubBotConfigCache = hubBotConfigFromResponse(res);
 return hubBotConfigCache;
}
function syncHubBotDialog() {
 const hb = hubBotSnapshot();
 const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
 const summary = $('hubbotSettingsSummary');
 if (summary) summary.textContent = hubBotSettingsSummaryText(cfg, hb);
 renderHubBotApiProviderOptions();
 renderHubBotDecisionSection();
 const providerSel = $('hubbotApiProvider');
 const provider = text(cfg.provider).trim();
 if (providerSel && provider && Array.from(providerSel.options).some(o => o.value === provider)) providerSel.value = provider;
 if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = text(cfg.base_url);
 if ($('hubbotApiModel')) $('hubbotApiModel').value = text(cfg.model);
 if ($('hubbotApiKey')) $('hubbotApiKey').value = '';
 if ($('hubbotApiKeyClear')) $('hubbotApiKeyClear').checked = false;
 const oauthBound = cfg.auth_type === 'oauth_bearer' || cfg.auth_type === 'subscription' || text(cfg.provider) === 'oauth-bearer';
 if ($('hubbotOauthBaseUrl')) $('hubbotOauthBaseUrl').value = text(cfg.oauth_base_url || (oauthBound ? cfg.base_url : ''));
 if ($('hubbotOauthModel')) $('hubbotOauthModel').value = text(cfg.oauth_model || (oauthBound ? cfg.model : ''));
 if ($('hubbotOauthToken')) $('hubbotOauthToken').value = '';
 if ($('hubbotOauthRefreshUrl')) $('hubbotOauthRefreshUrl').value = text(cfg.oauth_refresh_url);
 if ($('hubbotOauthRefreshToken')) $('hubbotOauthRefreshToken').value = '';
 if ($('hubbotConfirmBeforeAction')) $('hubbotConfirmBeforeAction').checked = cfg.confirm_before_action !== false;
 if ($('hubbotAutoWelcome')) $('hubbotAutoWelcome').checked = cfg.auto_welcome !== false;
 if ($('hubbotProactiveWatchdog')) $('hubbotProactiveWatchdog').checked = hubBotWatchdogEnabled(cfg);
 if ($('hubbotStallMinutes')) $('hubbotStallMinutes').value = String(hubBotClampStallMinutes(cfg.stall_threshold_minutes));
 if ($('hubbotSystemPromptExtra')) $('hubbotSystemPromptExtra').value = text(cfg.system_prompt_extra);
 if ($('hubbotUserTimezone')) $('hubbotUserTimezone').value = text(cfg.user_timezone);
 const keyHint = $('hubbotApiKeyHint');
 if (keyHint) {
  const hint = text(cfg.api_key_hint).trim();
  keyHint.textContent = hint ? t('저장된 키: ', 'Saved key: ') + hint : t('저장된 키는 다시 표시하지 않습니다. 비워두면 기존 키를 그대로 유지합니다.', 'Saved keys are never shown again. Leave blank to keep the existing key.');
 }
 const oauthState = $('hubbotOauthState');
 if (oauthState) oauthState.textContent = text(cfg.oauth_connected) === 'true' || cfg.oauth_connected === true ? t('연결됨', 'Connected') : t('선택 사항', 'Optional');
 renderHubBotSubCards();
 renderHubBotAuthCard();
 renderHubBotDefaultGuidelines();
 renderHubBotMemories();
 renderHubBotMissions();
 renderHubBotRoutines();
 renderHubBotJobs();
}
function renderHubBotSubCards() {
 const host = $('hubbotSubCards');
 if (!host) return;
 host.replaceChildren();
 for (const p of HUBBOT_AUTH_PROVIDERS) {
  const card = el('div', 'hubbot-card');
  const head = el('div', 'hubbot-card-head');
  head.append(el('span', 'hubbot-card-title', t(p.titleKo, p.titleEn)));
  const status = hubBotProviderStatus(hubBotConfigCache, p.id);
  const state = el('span', 'hubbot-card-state ' + status.tone, status.label);
  head.append(state);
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
function renderHubBotAuthCard() {
 const card = $('hubbotAuthCard');
 if (!card) return;
 const flow = hubBotAuthFlow && typeof hubBotAuthFlow === 'object' ? hubBotAuthFlow : null;
 card.hidden = !flow;
 if (!flow) return;
 const url = $('hubbotAuthUrl');
 if (url) {
  const href = text(flow.authorization_url).trim();
  url.hidden = !href;
  if (href) {
   url.href = href;
   url.textContent = t('인증 페이지 열기', 'Open sign-in page') + ' · ' + href;
  }
 }
 const code = $('hubbotAuthUserCode');
 const copyBtn = $('hubbotAuthCopyCodeBtn');
 const userCode = text(flow.user_code).trim();
 if (code) {
  code.hidden = !userCode;
  code.textContent = userCode;
 }
 if (copyBtn) copyBtn.hidden = !userCode;
 const pasteRow = $('hubbotAuthPasteRow');
 const submitBtn = $('hubbotAuthSubmitCodeBtn');
 const accepts = flow.accepts_code_paste === true;
 if (pasteRow) pasteRow.hidden = !accepts;
 if (submitBtn) submitBtn.hidden = !accepts;
 const title = $('hubbotAuthTitle');
 if (title) title.textContent = t('구독 연결 진행 중', 'Subscription Sign-In in Progress') + (flow.provider ? ' · ' + flow.provider : '');
 const statusMap = {
  starting: t('연결을 준비하는 중…', 'Preparing sign-in…'),
  waiting: t('브라우저에서 인증을 기다리는 중…', 'Waiting for browser authorization…'),
  pending: t('브라우저에서 인증을 기다리는 중…', 'Waiting for browser authorization…'),
  awaiting_code: t('표시된 코드를 입력해 주세요.', 'Enter the displayed code.'),
  succeeded: t('연결되었습니다.', 'Connected.'),
  failed: t('연결에 실패했습니다. 다시 시도해 주세요.', 'Sign-in failed. Please try again.'),
  cancelled: t('연결이 취소되었습니다.', 'Sign-in cancelled.'),
  expired: t('인증 시간이 만료되었습니다. 다시 시작해 주세요.', 'The sign-in expired. Please start again.'),
 };
 const statusText = statusMap[text(flow.status).toLowerCase()] || text(flow.status);
 setHubBotAuthStatus(statusText, hubBotIsTerminalAuthStatus(flow.status) && text(flow.status).toLowerCase() !== 'succeeded' ? 'error' : 'success');
 const signOutBtn = $('hubbotAuthSignOutBtn');
 if (signOutBtn) signOutBtn.dataset.provider = text(flow.provider).trim();
}
async function openHubBotSettingsDialog(trigger = null, tabId = 'hubbotTabSub') {
 const dlg = $('hubbotSettingsDialog');
 if (!dlg) return;
 if (!hubBotSnapshot()) return;
 hubBotSettingsReturnFocus = trigger || document.activeElement;
 setHubBotSettingsStatus('', 'success');
 setHubBotAuthStatus('', 'success');
 activateHubBotTab(tabId, false);
 if (!dlg.open) dlg.showModal();
 renderHubBotSubCards();
 renderHubBotAuthCard();
 renderHubBotMemories();
 renderHubBotMissions();
 renderHubBotRoutines();
 renderHubBotJobs();
 try {
  await loadHubBotConfig(true);
  syncHubBotDialog();
 } catch (error) {
  setHubBotSettingsStatus(error && error.message ? error.message : t('설정을 불러오지 못했습니다.', 'Could not load settings.'), 'error');
 }
 void loadHubBotMemories(true);
 void loadHubBotMissions(true);
 void loadHubBotBriefing(true);
 void loadHubBotSkills(true);
 void loadHubBotDreamHistory(true);
 void loadHubBotEvolutions(true);
 if (tabId !== 'hubbotTabJobs') void loadHubBotJobs(false);
}
function closeHubBotSettingsDialog() {
 const dlg = $('hubbotSettingsDialog');
 stopHubBotAuthPolling();
 if (dlg && dlg.open) dlg.close();
}
function startHubBotAuthPolling() {
 stopHubBotAuthPolling();
 const flowId = hubBotAuthFlow ? text(hubBotAuthFlow.flow_id).trim() : '';
 if (!flowId) return;
 hubBotAuthTimer = setInterval(async () => {
  if (!hubBotAuthFlow || text(hubBotAuthFlow.flow_id).trim() !== flowId) {
   stopHubBotAuthPolling();
   return;
  }
  try {
   const res = await api('/api/hubbot/auth/status?flow_id=' + encodeURIComponent(flowId));
   const next = hubBotAuthFlowFromResponse(res, hubBotAuthFlow.provider);
   hubBotAuthFlow = { ...hubBotAuthFlow, ...next, flow_id: text(next.flow_id || flowId) };
   renderHubBotAuthCard();
   if (hubBotIsTerminalAuthStatus(hubBotAuthFlow.status)) {
    stopHubBotAuthPolling();
    if (text(hubBotAuthFlow.status).toLowerCase() === 'succeeded') {
     hubBotConfigCache = null;
     try {
      await loadHubBotConfig(true);
      syncHubBotDialog();
     } catch {}
     await refresh();
    }
   }
  } catch (error) {
   setHubBotAuthStatus(error && error.message ? error.message : t('인증 상태를 확인하지 못했습니다.', 'Could not check sign-in status.'), 'error');
   stopHubBotAuthPolling();
  }
 }, 2000);
}
async function startHubBotAuth(provider) {
 stopHubBotAuthPolling();
 setHubBotSettingsStatus('', 'success');
 setHubBotAuthStatus(t('연결을 준비하는 중…', 'Preparing sign-in…'), 'success');
 try {
  const res = await api('/api/hubbot/auth/start', { method: 'POST', body: JSON.stringify(buildHubBotAuthStartBody(provider)) });
  hubBotAuthFlow = hubBotAuthFlowFromResponse(res, provider);
  renderHubBotAuthCard();
  startHubBotAuthPolling();
 } catch (error) {
  hubBotAuthFlow = null;
  renderHubBotAuthCard();
  setHubBotSettingsStatus(error && error.message ? error.message : t('구독 연결을 시작하지 못했습니다.', 'Could not start subscription sign-in.'), 'error');
 }
}
async function submitHubBotAuthCode() {
 const flowId = hubBotAuthFlow ? text(hubBotAuthFlow.flow_id).trim() : '';
 const code = $('hubbotAuthCodeInput') ? $('hubbotAuthCodeInput').value.trim() : '';
 if (!flowId || !code) {
  setHubBotAuthStatus(t('인증 코드를 입력해 주세요.', 'Enter the authorization code.'), 'error');
  return;
 }
 const btn = $('hubbotAuthSubmitCodeBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/auth/submit-code', { method: 'POST', body: JSON.stringify({ flow_id: flowId, code }) });
  const next = hubBotAuthFlowFromResponse(res, hubBotAuthFlow.provider);
  hubBotAuthFlow = { ...hubBotAuthFlow, ...next, flow_id: text(next.flow_id || flowId) };
  renderHubBotAuthCard();
  if (hubBotIsTerminalAuthStatus(hubBotAuthFlow.status)) stopHubBotAuthPolling();
 } catch (error) {
  setHubBotAuthStatus(error && error.message ? error.message : t('코드를 제출하지 못했습니다.', 'Could not submit the code.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function cancelHubBotAuth() {
 const flowId = hubBotAuthFlow ? text(hubBotAuthFlow.flow_id).trim() : '';
 stopHubBotAuthPolling();
 try {
  if (flowId) await api('/api/hubbot/auth/cancel', { method: 'POST', body: JSON.stringify({ flow_id: flowId }) });
 } catch {}
 hubBotAuthFlow = null;
 renderHubBotAuthCard();
 setHubBotAuthStatus('', 'success');
}
async function signOutHubBotAuth() {
 const provider = text(($('hubbotAuthSignOutBtn') && $('hubbotAuthSignOutBtn').dataset.provider) || (hubBotAuthFlow && hubBotAuthFlow.provider) || ($('hubbotApiProvider') && $('hubbotApiProvider').value)).trim();
 stopHubBotAuthPolling();
 try {
  await api('/api/hubbot/auth/signout', { method: 'POST', body: JSON.stringify({ provider }) });
  hubBotAuthFlow = null;
  renderHubBotAuthCard();
  hubBotConfigCache = null;
  await loadHubBotConfig(true);
  syncHubBotDialog();
  setHubBotSettingsStatus(t('연결을 해제했습니다.', 'Disconnected.'), 'success');
 } catch (error) {
  setHubBotSettingsStatus(error && error.message ? error.message : t('연결을 해제하지 못했습니다.', 'Could not disconnect.'), 'error');
 }
}
function collectHubBotConfigFormValues() {
 return {
  provider: $('hubbotApiProvider') ? $('hubbotApiProvider').value : '',
  baseUrl: $('hubbotApiBaseUrl') ? $('hubbotApiBaseUrl').value : '',
  model: $('hubbotApiModel') ? $('hubbotApiModel').value : '',
  apiKey: $('hubbotApiKey') ? $('hubbotApiKey').value : '',
  clearApiKey: Boolean($('hubbotApiKeyClear') && $('hubbotApiKeyClear').checked),
  oauthBaseUrl: $('hubbotOauthBaseUrl') ? $('hubbotOauthBaseUrl').value : '',
  oauthModel: $('hubbotOauthModel') ? $('hubbotOauthModel').value : '',
  oauthToken: $('hubbotOauthToken') ? $('hubbotOauthToken').value : '',
  oauthRefreshUrl: $('hubbotOauthRefreshUrl') ? $('hubbotOauthRefreshUrl').value : '',
  oauthRefreshToken: $('hubbotOauthRefreshToken') ? $('hubbotOauthRefreshToken').value : '',
  confirmBeforeAction: Boolean($('hubbotConfirmBeforeAction') && $('hubbotConfirmBeforeAction').checked),
  autoWelcome: Boolean($('hubbotAutoWelcome') && $('hubbotAutoWelcome').checked),
  proactiveWatchdog: $('hubbotProactiveWatchdog') ? Boolean($('hubbotProactiveWatchdog').checked) : true,
  stallThresholdMinutes: $('hubbotStallMinutes') ? $('hubbotStallMinutes').value : 15,
  systemPromptExtra: $('hubbotSystemPromptExtra') ? $('hubbotSystemPromptExtra').value : '',
  userTimezone: $('hubbotUserTimezone') ? $('hubbotUserTimezone').value : '',
 };
}
async function saveHubBotConfig() {
 const btn = $('hubbotSaveBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 setHubBotSettingsStatus(t('저장 중…', 'Saving…'), 'success');
 try {
  const payload = buildHubBotConfigPayload(collectHubBotConfigFormValues(), hubBotConfigCache || {});
 Object.assign(payload, buildHubBotDecisionPayload(collectHubBotDecisionFormValues()));
  const res = await api('/api/hubbot/config', { method: 'PUT', body: JSON.stringify(payload) });
  hubBotConfigCache = hubBotConfigFromResponse(res);
  syncHubBotDialog();
  setHubBotSettingsStatus(t('저장했습니다.', 'Saved.'), 'success');
  await refresh();
 } catch (error) {
  setHubBotSettingsStatus(error && error.message ? error.message : t('저장하지 못했습니다.', 'Could not save.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function testHubBotConnection() {
 const btn = $('hubbotTestBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 setHubBotSettingsStatus(t('연결을 확인하는 중…', 'Testing connection…'), 'success');
 try {
  const res = await api('/api/hubbot/test', { method: 'POST', body: '{}' });
  const ok = res && (res.ok === true || res.success === true || text(res.status) === 'ok');
  setHubBotSettingsStatus(text(res && (res.message || res.detail)) || (ok ? t('연결이 정상입니다.', 'Connection is healthy.') : t('연결을 확인하지 못했습니다.', 'Connection check failed.')), ok ? 'success' : 'error');
 } catch (error) {
  setHubBotSettingsStatus(error && error.message ? error.message : t('연결 테스트에 실패했습니다.', 'Connection test failed.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
let hubBotDecisionLocalStatusCache = null;
let hubBotDecisionLocalLoading = '';
let hubBotDecisionInstalling = false;

function collectHubBotDecisionFormValues() {
 return {
  mode: $('hubbotDecisionMode') ? $('hubbotDecisionMode').value : 'off',
  enabled: Boolean($('hubbotDecisionEnabled') && $('hubbotDecisionEnabled').checked),
  provider: $('hubbotDecisionProvider') ? $('hubbotDecisionProvider').value : '',
  model: $('hubbotDecisionModel') ? $('hubbotDecisionModel').value : '',
  baseUrl: $('hubbotDecisionBaseUrl') ? $('hubbotDecisionBaseUrl').value : '',
  apiKey: $('hubbotDecisionApiKey') ? $('hubbotDecisionApiKey').value : '',
  threshold: $('hubbotDecisionThreshold') ? $('hubbotDecisionThreshold').value : HUBBOT_DECISION_DEFAULT_THRESHOLD,
 };
}
function renderHubBotDecisionProviderOptions() {
 const sel = $('hubbotDecisionProvider');
 if (!sel) return;
 const previous = text(sel.value).trim() || text((hubBotConfigCache || {}).decision_provider).trim();
 sel.replaceChildren();
 for (const provider of hubBotDecisionProviderCatalog(hubBotConfigCache)) {
  const option = document.createElement('option');
  option.value = provider.id;
  option.textContent = provider.label || provider.id;
  sel.appendChild(option);
 }
 if (previous && !Array.from(sel.options).some(option => option.value === previous)) {
  const option = document.createElement('option');
  option.value = previous;
  option.textContent = previous;
  sel.appendChild(option);
 }
 if (previous && Array.from(sel.options).some(option => option.value === previous)) sel.value = previous;
}
function syncHubBotDecisionModeUi() {
 const modeEl = $('hubbotDecisionMode');
 const mode = hubBotDecisionMode(modeEl ? modeEl.value : 'off');
 const enabledEl = $('hubbotDecisionEnabled');
 if (enabledEl) enabledEl.checked = hubBotDecisionEnabledForMode(mode);
 renderHubBotDecisionLocalPanel();
}
function renderHubBotDecisionStats() {
 const host = $('hubbotDecisionStats');
 if (!host) return;
 const stats = hubBotDecisionStats((hubBotConfigCache || {}).decision_stats);
 host.replaceChildren();
 if (!stats.total_calls) {
  host.append(el('span', 'hubbot-decision-metric', hubBotDecisionStatsText(stats)));
  return;
 }
 for (const item of hubBotDecisionStatsItems(stats)) {
  const chip = el('span', 'hubbot-decision-metric', item.label + ' ');
  chip.append(el('strong', null, String(item.value)));
  host.append(chip);
 }
}
function renderHubBotDecisionLocalPanel() {
 const panel = $('hubbotDecisionLocalPanel');
 if (!panel) return;
 const sel = $('hubbotDecisionProvider');
 const provider = text(sel ? sel.value : '').trim();
 if (!isHubBotLocalDecisionProvider(provider)) {
  panel.hidden = true;
  return;
 }
 panel.hidden = false;
 const pid = hubBotDecisionLocalProviderId(provider);
 const ollaya = pid === 'local-ollaya';
 const titleEl = $('hubbotDecisionLocalTitle');
 if (titleEl) {
  titleEl.textContent = ollaya
   ? t('로컬 Ollaya (System-1 · 승인 후 설치)', 'Local Ollaya (System-1 · install with approval)')
   : t('로컬 Ollama (/v1/systemone · 승인 후 설치)', 'Local Ollama (/v1/systemone · install with approval)');
 }
 const hintEl = $('hubbotDecisionLocalHint');
 if (hintEl) {
  hintEl.textContent = t(
   '서버에서 실행되는 출력 토큰 0 System-1 모델입니다. 설치 전에 모델 이름과 대략적인 다운로드 크기를 확인하고 한 번 더 승인해 주세요.',
   'Zero-output-token System-1 models that run on the server. Check the model name and download size, then approve the install once more.'
  );
 }
 const cache = hubBotDecisionLocalStatusCache && hubBotDecisionLocalStatusCache.provider === pid ? hubBotDecisionLocalStatusCache : null;
 const stateEl = $('hubbotDecisionLocalState');
 if (stateEl) {
  stateEl.textContent = cache ? cache.label : t('확인 중…', 'Checking…');
  stateEl.className = 'hubbot-card-state ' + (cache ? cache.tone : '');
 }
 const host = $('hubbotDecisionLocalList');
 if (!host) return;
 host.replaceChildren();
 if (!cache) {
  host.append(el('p', 'hubbot-ops-empty', ollaya
   ? t('로컬 Ollaya 상태를 확인하는 중입니다.', 'Checking the local Ollaya status.')
   : t('로컬 Ollama 상태를 확인하는 중입니다.', 'Checking the local Ollama status.')));
  return;
 }
 if (!cache.installed) {
  host.append(el('p', 'hubbot-card-note', ollaya
   ? t('서버에 Ollaya System-1 런타임이 설치되어 있지 않습니다. 아래 모델을 설치하면 로컬에서 바로 판단합니다.', 'The Ollaya System-1 runtime is not installed on the server. Install one of the models below to decide locally.')
   : t('서버에 Ollama /v1/systemone 런타임이 설치되어 있지 않습니다. 아래 모델을 설치하면 로컬에서 바로 판단합니다.', 'The Ollama /v1/systemone runtime is not installed on the server. Install one of the models below to decide locally.')));
 }
 const specs = Array.isArray(cache.recommended) && cache.recommended.length ? cache.recommended : hubBotDecisionLocalModelCatalog(pid);
 for (const spec of specs) {
  const installed = cache.models.some(entry => hubBotDecisionLocalModelMatches(entry, spec.model));
  const row = el('div', 'hubbot-decision-model');
  row.setAttribute('role', 'listitem');
  const body = el('span', 'hubbot-decision-model-body');
  const label = text(spec.label).trim() || spec.model;
  const size = text(spec.size).trim();
  body.append(el('span', 'hubbot-decision-model-name', label.indexOf(spec.model) >= 0 ? label : label + ' · ' + spec.model));
  if (size) body.append(el('span', 'hubbot-decision-model-size', size));
  row.append(body);
  const acts = el('div', 'hubbot-decision-model-acts');
  const btn = el('button', installed ? 'hubbot-ops-badge is-active' : '', installed ? t('선택', 'Select') : t('승인 후 설치', 'Install with approval'));
  btn.type = 'button';
  btn.setAttribute('aria-label', installed ? t(label + ' 모델 선택', 'Select the ' + label + ' model') : t(label + ' 모델 승인 후 설치', 'Install the ' + label + ' model after approval'));
  if (installed) {
   btn.addEventListener('click', () => {
    if ($('hubbotDecisionModel')) $('hubbotDecisionModel').value = spec.model;
    status('hubbotDecisionLocalStatus', t(label + ' 모델을 선택했습니다.', 'Selected the ' + label + ' model.'), 'success');
   });
  } else {
   btn.addEventListener('click', () => { void installHubBotDecisionLocalModel(spec.model, pid); });
  }
  acts.append(btn);
  row.append(acts);
  host.append(row);
 }
}
async function loadHubBotDecisionLocalStatus(providerId, force = false) {
 const pid = hubBotDecisionLocalProviderId(providerId);
 if (!pid) return null;
 if (!hubBotSnapshot()) return null;
 const cached = hubBotDecisionLocalStatusCache && hubBotDecisionLocalStatusCache.provider === pid ? hubBotDecisionLocalStatusCache : null;
 if (hubBotDecisionLocalLoading === pid) return cached;
 if (!force && cached) return cached;
 hubBotDecisionLocalLoading = pid;
 const unavailable = { provider: pid, installed: false, running: false, models: [], recommended: hubBotDecisionLocalModelCatalog(pid), label: t('확인 불가', 'Unavailable'), tone: '' };
 try {
  const res = await hubBotOptionalGet('/api/hubbot/decision/local-status?provider=' + encodeURIComponent(pid));
  const status = res ? hubBotDecisionLocalStatus(res, pid) : null;
  hubBotDecisionLocalStatusCache = status ? { provider: pid, ...status } : unavailable;
 } catch {
  hubBotDecisionLocalStatusCache = unavailable;
 } finally {
  hubBotDecisionLocalLoading = '';
 }
 renderHubBotDecisionLocalPanel();
 return hubBotDecisionLocalStatusCache;
}
function applyHubBotDecisionProviderDefaults() {
 const sel = $('hubbotDecisionProvider');
 if (!sel) return;
 const provider = text(sel.value).trim();
 const def = hubBotDecisionProviderDefaultsFor(hubBotConfigCache, provider);
 if ($('hubbotDecisionModel')) $('hubbotDecisionModel').value = def.model;
 if ($('hubbotDecisionBaseUrl')) $('hubbotDecisionBaseUrl').value = def.baseUrl;
 const needsKey = hubBotDecisionProviderNeedsKey(hubBotConfigCache, provider);
 const keyInput = $('hubbotDecisionApiKey');
 if (keyInput) {
  keyInput.disabled = !needsKey;
  if (!needsKey) keyInput.value = '';
 }
 const badge = $('hubbotDecisionProviderBadge');
 if (badge) badge.textContent = hubBotDecisionProviderDescription(hubBotConfigCache, provider);
 const hint = $('hubbotDecisionApiKeyHint');
 if (hint) {
  hint.textContent = needsKey
   ? t('저장된 키는 다시 표시하지 않습니다. 비워두면 기존 키를 그대로 유지합니다.', 'Saved keys are never shown again. Leave blank to keep the existing key.')
   : t('이 제공자는 API 키가 필요 없습니다.', 'This provider does not need an API key.');
 }
 if (isHubBotLocalDecisionProvider(provider)) void loadHubBotDecisionLocalStatus(provider, false);
 syncHubBotDecisionModeUi();
}
function renderHubBotDecisionSection() {
 const section = $('hubbotDecisionSection');
 if (!section) return;
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 renderHubBotDecisionProviderOptions();
 const providerSel = $('hubbotDecisionProvider');
 const savedProvider = text(cfg.decision_provider).trim();
 if (providerSel && savedProvider && Array.from(providerSel.options).some(option => option.value === savedProvider)) providerSel.value = savedProvider;
 const provider = providerSel ? text(providerSel.value).trim() : savedProvider;
 if ($('hubbotDecisionMode')) $('hubbotDecisionMode').value = hubBotDecisionModeFromConfig(cfg);
 const def = hubBotDecisionProviderDefaultsFor(cfg, provider);
 if ($('hubbotDecisionModel')) $('hubbotDecisionModel').value = text(cfg.decision_model).trim() || def.model;
 if ($('hubbotDecisionBaseUrl')) $('hubbotDecisionBaseUrl').value = text(cfg.decision_base_url).trim() || def.baseUrl;
 if ($('hubbotDecisionApiKey')) $('hubbotDecisionApiKey').value = '';
 if ($('hubbotDecisionThreshold')) $('hubbotDecisionThreshold').value = hubBotDecisionThreshold(cfg.decision_confidence_threshold).toFixed(2);
 const needsKey = hubBotDecisionProviderNeedsKey(cfg, provider);
 if ($('hubbotDecisionApiKey')) $('hubbotDecisionApiKey').disabled = !needsKey;
 const badge = $('hubbotDecisionProviderBadge');
 if (badge) badge.textContent = hubBotDecisionProviderDescription(cfg, provider);
 const hint = $('hubbotDecisionApiKeyHint');
 const savedHint = text(cfg.decision_api_key_hint).trim();
 if (hint) {
  if (!needsKey) hint.textContent = t('이 제공자는 API 키가 필요 없습니다.', 'This provider does not need an API key.');
  else if (savedHint) hint.textContent = t('저장된 키: ', 'Saved key: ') + savedHint;
  else hint.textContent = t('저장된 키는 다시 표시하지 않습니다. 비워두면 기존 키를 그대로 유지합니다.', 'Saved keys are never shown again. Leave blank to keep the existing key.');
 }
 renderHubBotDecisionStats();
 syncHubBotDecisionModeUi();
 if (isHubBotLocalDecisionProvider(provider) && (!hubBotDecisionLocalStatusCache || hubBotDecisionLocalStatusCache.provider !== hubBotDecisionLocalProviderId(provider))) void loadHubBotDecisionLocalStatus(provider, false);
}
async function testHubBotDecision() {
 const btn = $('hubbotDecisionTestBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotDecisionStatus', t('디시전 모델을 확인하는 중…', 'Testing the decision model…'), 'success');
 const values = collectHubBotDecisionFormValues();
 const body = {
  decision_provider: text(values.provider).trim(),
  decision_model: text(values.model).trim(),
  decision_base_url: text(values.baseUrl).trim(),
  decision_api_key: text(values.apiKey).trim(),
  decision_confidence_threshold: hubBotDecisionThreshold(values.threshold),
 };
 try {
  let res = null;
  try {
   res = await api('/api/hubbot/decision/test', { method: 'POST', body: JSON.stringify(body) });
  } catch (error) {
   if (!isHubBotEndpointMissing(error)) throw error;
  }
  if (!res) {
   status('hubbotDecisionStatus', t('이 허브는 디시전 모델 테스트를 지원하지 않습니다.', 'This hub does not support decision model tests.'), 'error');
   return;
  }
  status('hubbotDecisionStatus', hubBotDecisionTestSummary(res), hubBotDecisionTestFailed(res) ? 'error' : 'success');
 } catch (error) {
  status('hubbotDecisionStatus', error && error.message ? error.message : t('디시전 테스트에 실패했습니다.', 'Decision test failed.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function installHubBotDecisionLocalModel(model, providerId) {
 const name = text(model).trim();
 const sel = $('hubbotDecisionProvider');
 const pid = hubBotDecisionLocalProviderId(text(providerId).trim() || text(sel ? sel.value : ''));
 if (!name || hubBotDecisionInstalling) return;
 const confirmed = window.confirm(hubBotDecisionInstallConfirmText(name, pid));
 if (!confirmed) {
  status('hubbotDecisionLocalStatus', t('설치를 취소했습니다.', 'Installation cancelled.'), 'success');
  return;
 }
 hubBotDecisionInstalling = true;
 status('hubbotDecisionLocalStatus', t(name + ' 모델을 설치하는 중… 다운로드에는 몇 분이 걸릴 수 있습니다.', 'Installing ' + name + '… the download can take a few minutes.'), 'success');
 try {
  await api('/api/hubbot/decision/local-install', { method: 'POST', body: JSON.stringify(hubBotDecisionInstallBody(name, pid)) });
  status('hubbotDecisionLocalStatus', t(name + ' 모델 설치를 요청했습니다.', 'Requested installation of ' + name + '.'), 'success');
  await loadHubBotDecisionLocalStatus(pid, true);
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   status('hubbotDecisionLocalStatus', t('이 허브는 로컬 모델 설치를 지원하지 않습니다.', 'This hub does not support local model installation.'), 'error');
  } else {
   status('hubbotDecisionLocalStatus', error && error.message ? error.message : t('로컬 모델을 설치하지 못했습니다.', 'Could not install the local model.'), 'error');
  }
 } finally {
  hubBotDecisionInstalling = false;
 }
}
async function resetHubBotConfig() {
 if (!window.confirm(t('허브봇 설정을 지우고 1단계 기본 모드로 돌아갈까요?', 'Clear HubBot settings and return to Stage 1 basic mode?'))) return;
 const btn = $('hubbotResetBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  await api('/api/hubbot/config', { method: 'DELETE' });
  hubBotConfigCache = null;
  hubBotAuthFlow = null;
  stopHubBotAuthPolling();
  renderHubBotAuthCard();
  syncHubBotDialog();
  setHubBotSettingsStatus(t('기본 모드로 초기화했습니다.', 'Reset to basic mode.'), 'success');
  await refresh();
 } catch (error) {
  setHubBotSettingsStatus(error && error.message ? error.message : t('초기화하지 못했습니다.', 'Could not reset.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
const HUBBOT_NEEDS_BAR_SESSION_KEY = 'peers_bridge.hubbotNeedsBarDismissed';
let hubBotBriefingCache = null;
let hubBotBriefingAt = 0;
let hubBotBriefingLoading = false;
let hubBotMemoriesCache = [];
let hubBotMissionsCache = [];
let hubBotMemoriesAvailable = true;
let hubBotDefaultGuidelinesSeedAvailable = true;
let hubBotMissionsAvailable = true;
let hubBotMemoriesLoading = false;
let hubBotMissionsLoading = false;
let hubBotSkillsCache = [];
let hubBotEnabledSkillsCache = [];
let hubBotSkillsAvailable = true;
let hubBotSkillsLoading = false;
let hubBotSkillsSaving = false;
let hubBotDreamAvailable = true;
let hubBotDreamRunning = false;
let hubBotDreamSummaryCache = '';
let hubBotDreamLastRun = null;
let hubBotEvolutionsCache = [];
let hubBotEvolutionsAvailable = true;
let hubBotEvolutionsLoading = false;
let hubBotEvolutionDeciding = false;
let hubBotNeedsBarDismissed = false;
try { hubBotNeedsBarDismissed = sessionStorage.getItem(HUBBOT_NEEDS_BAR_SESSION_KEY) === '1'; } catch {}
function hubBotApiStatus(error) {
 const code = error && typeof error === 'object' ? Number(error.status) : NaN;
 return Number.isFinite(code) ? code : 0;
}
function isHubBotEndpointMissing(error) {
 const code = hubBotApiStatus(error);
 return code === 404 || code === 405 || code === 501;
}
async function hubBotOptionalGet(path) {
 try { return await api(path, { method: 'GET' }); }
 catch (error) { if (isHubBotEndpointMissing(error)) return null; throw error; }
}
function hubBotSnapshotNumber(name) {
 const hb = hubBotSnapshot();
 return hb ? hubBotCount(hb[name]) : 0;
}
function hubBotNeedsBarVisible() {
 return Boolean(hubBotSnapshot()) && activeRoomId === HUBBOT_ROOM_ID && !hubBotNeedsBarDismissed;
}
function closeHubBotStalledPopover(restoreFocus = false) {
 const pop = $('hubbotStalledPopover');
 const btn = $('hubbotNeedsYouStalledBtn');
 if (pop) pop.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus && typeof btn.focus === 'function') btn.focus();
 }
}
function renderHubBotStalledPopover(popoverEl, items, callbacks) {
 if (!popoverEl) return 0;
 const doc = popoverEl.ownerDocument || (typeof document !== 'undefined' ? document : null);
 if (!doc) return 0;
 const _t = typeof t === 'function' ? t : (ko) => ko;
 const cb = callbacks && typeof callbacks === 'object' ? callbacks : {};
 const list = Array.isArray(items) ? items : [];
 popoverEl.replaceChildren();
 let rendered = 0;
 for (const item of list) {
  if (!item || typeof item !== 'object') continue;
  const row = doc.createElement('div');
  row.className = 'hubbot-stalled-row';
  if (item.id != null && String(item.id) !== '') row.setAttribute('data-task-id', String(item.id));
  const main = doc.createElement('div');
  main.className = 'hubbot-stalled-main';
  const titleLine = doc.createElement('div');
  titleLine.className = 'hubbot-stalled-title';
  if (item.id != null && String(item.id) !== '') {
   const idSpan = doc.createElement('span');
   idSpan.className = 'hubbot-stalled-id';
   idSpan.textContent = '#' + String(item.id);
   titleLine.appendChild(idSpan);
  }
  const nameSpan = doc.createElement('span');
  nameSpan.className = 'hubbot-stalled-name';
  nameSpan.textContent = String(item.title || '').trim() || _t('제목 없는 업무', 'Untitled task');
  titleLine.appendChild(nameSpan);
  main.appendChild(titleLine);
  const metaParts = [];
  const assignees = Array.isArray(item.assignee_names) ? item.assignee_names.filter(Boolean) : [];
  if (assignees.length) metaParts.push(assignees.join(', '));
  const idleMin = Math.max(0, Number(item.idle_minutes) || 0);
  if (idleMin > 0) metaParts.push(_t(idleMin + '분 무응답', idleMin + 'm idle'));
  if (metaParts.length) {
   const metaLine = doc.createElement('div');
   metaLine.className = 'hubbot-stalled-meta';
   metaLine.textContent = metaParts.join(' · ');
   main.appendChild(metaLine);
  }
  row.appendChild(main);
  const acts = doc.createElement('div');
  acts.className = 'hubbot-stalled-acts';
  const inspectBtn = doc.createElement('button');
  inspectBtn.type = 'button';
  inspectBtn.className = 'hubbot-stalled-act is-primary';
  inspectBtn.setAttribute('data-stalled-action', 'inspect');
  inspectBtn.textContent = _t('업무 보기', 'Inspect task');
  inspectBtn.addEventListener('click', () => {
   if (typeof cb.onInspectTask === 'function') cb.onInspectTask(item, inspectBtn);
  });
  acts.appendChild(inspectBtn);
  const roomId = String(item.room_id || '').trim();
  if (roomId) {
   const roomBtn = doc.createElement('button');
   roomBtn.type = 'button';
   roomBtn.className = 'hubbot-stalled-act';
   roomBtn.setAttribute('data-stalled-action', 'room');
   roomBtn.textContent = _t('대화방', 'Open room');
   roomBtn.addEventListener('click', () => {
    if (typeof cb.onOpenRoom === 'function') cb.onOpenRoom(item, roomBtn);
   });
   acts.appendChild(roomBtn);
  }
  row.appendChild(acts);
  popoverEl.appendChild(row);
  rendered += 1;
 }
 return rendered;
}
function hubBotStalledPopoverCallbacks() {
 return {
  onInspectTask: (item, btn) => {
   closeHubBotStalledPopover(false);
   if (typeof closeMessengerIfOpenForNav === 'function') closeMessengerIfOpenForNav();
   if (typeof focusBoardTask === 'function') focusBoardTask(item.id);
   if (typeof openTaskInspector === 'function') openTaskInspector(item.id, btn);
  },
  onOpenRoom: (item) => {
   closeHubBotStalledPopover(false);
   if (item && item.room_id && typeof openMessengerRoom === 'function') {
    openMessengerRoom(item.room_id, { explicitJump: true });
   }
  },
 };
}
function renderHubBotNeedsYouBar() {
 const bar = $('hubbotNeedsYouBar');
 if (!bar) return;
 const show = hubBotNeedsBarVisible();
 bar.hidden = !show;
 if (!show) {
  closeHubBotStalledPopover(false);
  return;
 }
 if (!bar.dataset.hrcInit) { bar.dataset.hrcInit = '1'; bar.classList.add('is-collapsed'); }
 const briefing = normalizeHubBotBriefing(hubBotBriefingCache || { needs_you_count: hubBotSnapshotNumber('needs_you_count') });
 const count = briefing.needs_you_count || hubBotSnapshotNumber('needs_you_count');
 const badge = $('hubbotNeedsYouBadge');
 if (badge) {
  badge.textContent = count > 0 ? t('확인 필요 ' + count + '건', count + ' need you') : t('모든 봇 정상', 'All bots healthy');
  badge.classList.toggle('is-clear', count === 0);
 }
 const summary = $('hubbotNeedsYouSummary');
 if (summary) summary.textContent = hubBotBriefingSummaryText(briefing);
 const stalledBtn = $('hubbotNeedsYouStalledBtn');
 const stalledPopover = $('hubbotStalledPopover');
 const stalledItems = briefing && Array.isArray(briefing.stalled_task_items) ? briefing.stalled_task_items : [];
 if (stalledBtn) {
  const hasStalled = stalledItems.length > 0;
  stalledBtn.hidden = !hasStalled;
  if (hasStalled) {
   const stalledLbl = t('멈춘 업무 ' + stalledItems.length, stalledItems.length + ' stalled');
   setKubBtnLabel(stalledBtn, stalledLbl);
   const tipTitles = stalledItems.map(item => (item.id ? ('#' + item.id + ' ') : '') + (item.title || '')).filter(Boolean).join(', ');
   stalledBtn.title = tipTitles ? (stalledLbl + ': ' + tipTitles) : stalledLbl;
   stalledBtn.setAttribute('aria-label', stalledBtn.title);
   const popOpen = Boolean(stalledPopover && !stalledPopover.hidden);
   stalledBtn.setAttribute('aria-expanded', String(popOpen));
   if (stalledPopover && popOpen) {
    renderHubBotStalledPopover(stalledPopover, stalledItems, hubBotStalledPopoverCallbacks());
   }
  } else {
   closeHubBotStalledPopover(false);
  }
 }
 const memCount = hubBotSnapshotNumber('active_memories_count') || hubBotMemoriesCache.filter(m => m.active).length;
 const missionCount = hubBotSnapshotNumber('running_missions_count') || hubBotMissionsCache.filter(m => m.status === 'running').length;
 setKubBtnLabel('hubbotNeedsYouScanBtn', t('지금 점검', 'Scan now'));
 const jumpBtn = $('hubbotNeedsYouApprovalJumpBtn');
 if (jumpBtn) {
  const items = briefing && Array.isArray(briefing.pending_approval_items) ? briefing.pending_approval_items : [];
  jumpBtn.hidden = items.length === 0;
  const jumpLbl = items.length === 1 ? t('승인 카드 열기 ›', 'Open approval ›') : t('승인 카드 열기 (' + items.length + ') ›', 'Open approvals (' + items.length + ') ›');
  setKubBtnLabel(jumpBtn, jumpLbl);
  jumpBtn.setAttribute('aria-label', jumpLbl);
  jumpBtn.title = jumpLbl;
 }
 setKubBtnLabel('hubbotNeedsYouMemBtn', t('공유 규칙 (' + memCount + ')', 'Rules (' + memCount + ')'));
 setKubBtnLabel('hubbotNeedsYouMissionBtn', t('미션 (' + missionCount + ')', 'Missions (' + missionCount + ')'));
 setKubBtnLabel('hubbotNeedsYouRoutineBtn', t('루틴 (' + hubBotRoutinesCache.length + ')', 'Routines (' + hubBotRoutinesCache.length + ')'));
 const activeJobCount = typeof hubBotActiveJobCount === 'function' ? hubBotActiveJobCount() : 0;
 const jobsNeedBtn = $('hubbotNeedsYouJobsBtn');
 if (jobsNeedBtn) {
  jobsNeedBtn.hidden = activeJobCount === 0;
  setKubBtnLabel('hubbotNeedsYouJobsBtn', t('작업 (' + activeJobCount + ')', 'Jobs (' + activeJobCount + ')'));
 }
 const toggle = $('hubbotNeedsYouToggle');
 if (toggle) {
  const expanded = !bar.classList.contains('is-collapsed');
  toggle.setAttribute('aria-expanded', String(expanded));
  const chev = toggle.querySelector('.hubbot-needs-chev');
  if (chev) chev.textContent = expanded ? '⌄' : '›';
  const lbl = expanded ? t('확인 필요 요약 접기', 'Collapse the needs-you summary') : t('확인 필요 요약 펼치기', 'Expand the needs-you summary');
  toggle.setAttribute('aria-label', lbl);
  toggle.title = lbl;
 }
 syncChatQuickToolsBellDot();
}
async function loadHubBotBriefing(force = false) {
 if (!hubBotSnapshot()) return null;
 if (hubBotBriefingLoading) return hubBotBriefingCache;
 if (!force && hubBotBriefingCache && (Date.now() - hubBotBriefingAt) < 60000) return hubBotBriefingCache;
 hubBotBriefingLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/briefing');
  if (res) hubBotBriefingCache = normalizeHubBotBriefing(res);
  hubBotBriefingAt = Date.now();
 } catch {} finally {
  hubBotBriefingLoading = false;
 }
 renderHubBotNeedsYouBar();
 return hubBotBriefingCache;
}
async function scanHubBotWatchdog() {
 const btn = $('hubbotNeedsYouScanBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  let res = null;
  try {
   res = await api('/api/hubbot/watchdog/scan', { method: 'POST', body: JSON.stringify({ post_to_chat: true, force: true }) });
  } catch (error) {
   if (!isHubBotEndpointMissing(error)) throw error;
  }
  if (res) {
   hubBotBriefingCache = normalizeHubBotBriefing(res.briefing || res);
   hubBotBriefingAt = Date.now();
   const scanMsg = (typeof res.message === 'object' && res.message ? text(res.message.text) : text(res.message)).trim();
   if ((res.report_requested || res.delegated_to_background) && !scanMsg) {
    showToast(t('허브봇에게 실시간 점검·보고를 요청했습니다. 잠시 후 대화방에 보고가 올라옵니다.', 'Requested a live HubBot inspection report in chat.'), 'success');
   } else {
    showToast(scanMsg || t('점검을 마쳤습니다.', 'Scan complete.'), 'success');
   }
   await refresh();
  } else {
   showToast(t('이 허브는 능동 점검을 지원하지 않습니다.', 'This hub does not support proactive scans.'), 'warn');
  }
  renderHubBotNeedsYouBar();
 } catch (error) {
  showToast(error && error.message ? error.message : t('점검하지 못했습니다.', 'Could not scan.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function loadHubBotMemories(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotMemoriesLoading) return;
 if (!force && hubBotMemoriesCache.length) return;
 hubBotMemoriesLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/memories');
  hubBotMemoriesAvailable = res != null;
  if (res != null) hubBotMemoriesCache = hubBotMemoryList(res);
 } catch {} finally {
  hubBotMemoriesLoading = false;
 }
 renderHubBotMemories();
 renderHubBotNeedsYouBar();
}
async function addHubBotMemory() {
 const titleEl = $('hubbotMemTitle'), ruleEl = $('hubbotMemRule'), scopeEl = $('hubbotMemScope');
 const title = titleEl ? titleEl.value.trim() : '';
 const rule = ruleEl ? ruleEl.value.trim() : '';
 const scope = scopeEl ? text(scopeEl.value).trim() || 'global' : 'global';
 if (!rule) {
  status('hubbotMemStatus', t('규칙 내용을 입력해 주세요.', 'Enter the rule text.'), 'error');
  return;
 }
 const btn = $('hubbotMemAddBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotMemStatus', '', 'success');
 try {
  await api('/api/hubbot/memories', { method: 'POST', body: JSON.stringify({ title: title || rule.slice(0, 40), rule, scope, active: true }) });
  if (titleEl) titleEl.value = '';
  if (ruleEl) ruleEl.value = '';
  if (scopeEl) scopeEl.value = 'global';
  hubBotMemoriesCache = [];
  await loadHubBotMemories(true);
  status('hubbotMemStatus', t('규칙을 추가했습니다.', 'Rule added.'), 'success');
  if (titleEl && typeof titleEl.focus === 'function') titleEl.focus();
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotMemoriesAvailable = false;
   renderHubBotMemories();
   status('hubbotMemStatus', t('이 허브는 공유 규칙을 지원하지 않습니다.', 'This hub does not support shared rules.'), 'error');
  } else {
   status('hubbotMemStatus', error && error.message ? error.message : t('규칙을 추가하지 못했습니다.', 'Could not add the rule.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function toggleHubBotMemory(mem, btn, item) {
 if (!mem || !mem.id) return;
 const next = !mem.active;
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  await api('/api/hubbot/memories/' + encodeURIComponent(mem.id), { method: 'PATCH', body: JSON.stringify({ active: next }) });
  mem.active = next;
  if (btn) {
   btn.setAttribute('aria-pressed', String(next));
   btn.classList.toggle('is-active', next);
   btn.classList.toggle('is-muted', !next);
   btn.textContent = next ? t('사용 중', 'Active') : t('꺼짐', 'Off');
  }
  if (item) item.classList.toggle('is-inactive', !next);
  status('hubbotMemStatus', '', 'success');
  renderHubBotNeedsYouBar();
 } catch (error) {
  status('hubbotMemStatus', error && error.message ? error.message : t('규칙을 바꾸지 못했습니다.', 'Could not update the rule.'), 'error');
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function deleteHubBotMemory(mem) {
 if (!mem || !mem.id) return;
 try {
  await api('/api/hubbot/memories/' + encodeURIComponent(mem.id), { method: 'DELETE' });
  hubBotMemoriesCache = hubBotMemoriesCache.filter(m => m.id !== mem.id);
  renderHubBotMemories();
  renderHubBotNeedsYouBar();
  status('hubbotMemStatus', t('규칙을 삭제했습니다.', 'Rule deleted.'), 'success');
 } catch (error) {
  status('hubbotMemStatus', error && error.message ? error.message : t('규칙을 삭제하지 못했습니다.', 'Could not delete the rule.'), 'error');
 }
}
function renderHubBotDefaultGuidelines() {
 const card = $('hubbotDefaultGuidelinesDetails');
 const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
 const guidelines = hubBotDefaultGuidelines(cfg);
 const show = guidelines.length > 0;
 if (card) {
  card.classList.toggle('hidden', !show);
  card.hidden = !show;
 }
 const count = $('hubbotDefaultGuidelinesCount');
 if (count) count.textContent = t(guidelines.length + '개', guidelines.length + (guidelines.length === 1 ? ' rule' : ' rules'));
 const host = $('hubbotDefaultGuidelinesList');
 if (host) {
  host.replaceChildren();
  for (const item of guidelines) {
   const li = el('li', 'hubbot-guidelines-item');
   li.setAttribute('role', 'listitem');
   li.append(el('strong', 'hubbot-guidelines-name', item.title));
   if (item.rule) li.append(el('span', 'hubbot-guidelines-rule', item.rule));
   if (item.category) li.append(el('span', 'hubbot-guidelines-tag', item.category));
   host.append(li);
  }
 }
 const seedBtn = $('hubbotSeedDefaultGuidelinesBtn');
 if (seedBtn) {
  const seedable = show && hubBotDefaultGuidelinesSeedAvailable;
  seedBtn.classList.toggle('hidden', !seedable);
  seedBtn.hidden = !seedable;
 }
}
async function seedHubBotDefaultGuidelines() {
 const btn = $('hubbotSeedDefaultGuidelinesBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotSeedDefaultGuidelinesStatus', '', 'success');
 try {
  const res = await api('/api/hubbot/memories/seed-defaults', { method: 'POST', body: JSON.stringify({}) });
  const payload = hubBotPlainObject(res) || {};
  const memories = hubBotMemoryList(payload);
  if (memories.length) hubBotMemoriesCache = memories;
  hubBotMemoriesAvailable = true;
  const created = hubBotCount(payload.created_count) || (Array.isArray(payload.created) ? payload.created.length : 0);
  renderHubBotDefaultGuidelines();
  if (memories.length) renderHubBotMemories(); else await loadHubBotMemories(true);
  renderHubBotNeedsYouBar();
  status('hubbotSeedDefaultGuidelinesStatus', created > 0
   ? t('공용 기본 지침 ' + created + '건을 공유 규칙으로 추가했습니다.', 'Added ' + created + ' built-in guideline' + (created === 1 ? '' : 's') + ' as shared rules.')
   : t('모든 공용 기본 지침이 이미 등록되어 있습니다.', 'All built-in guidelines are already registered.'), 'success');
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotDefaultGuidelinesSeedAvailable = false;
   if (btn) { btn.disabled = true; btn.classList.add('hidden'); btn.hidden = true; }
   status('hubbotSeedDefaultGuidelinesStatus', '', 'success');
  } else {
   status('hubbotSeedDefaultGuidelinesStatus', error && error.message ? error.message : t('기본 지침을 불러오지 못했습니다.', 'Could not load the default guidelines.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
function renderHubBotMemories() {
 const host = $('hubbotMemList');
 if (!host) return;
 host.replaceChildren();
 if (!hubBotMemoriesAvailable) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 공유 규칙을 지원하지 않습니다. 연결된 허브를 업데이트하면 사용할 수 있습니다.', 'This hub does not support shared rules. Update the connected hub to use them.')));
  return;
 }
 if (!hubBotMemoriesCache.length) {
  const defaults = hubBotDefaultGuidelines(hubBotConfigCache);
  if (defaults.length) {
   host.append(el('p', 'hubbot-ops-empty', t('공용 기본 운영 지침 ' + defaults.length + '개가 이미 자동 적용 중입니다. 개별 규칙을 직접 켜고 끄거나 수정하려면 \'기본 지침 불러오기\'를 눌러 주세요.', defaults.length + ' built-in operating guidelines are already active. Press "Load Default Guidelines" to manage them individually.')));
   return;
  }
  host.append(el('p', 'hubbot-ops-empty', t('아직 공유 규칙이 없습니다. 위에서 첫 규칙을 추가해 보세요.', 'No shared rules yet. Add the first rule above.')));
  return;
 }
 for (const mem of hubBotMemoriesCache) {
  const item = el('div', 'hubbot-ops-item' + (mem.active ? '' : ' is-inactive'));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', mem.title || clipText(mem.rule, 40) || mem.id));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge', hubBotMemoryScopeLabel(mem.scope)));
  head.append(badges);
  item.append(head);
  if (mem.rule) item.append(el('p', 'hubbot-ops-rule', mem.rule));
  const acts = el('div', 'hubbot-ops-acts');
  const toggle = el('button', 'hubbot-ops-badge ' + (mem.active ? 'is-active' : 'is-muted'), mem.active ? t('사용 중', 'Active') : t('꺼짐', 'Off'));
  toggle.type = 'button';
  toggle.setAttribute('aria-pressed', String(mem.active));
  toggle.setAttribute('aria-label', t('이 규칙 사용 여부 바꾸기', 'Toggle this rule'));
  toggle.addEventListener('click', () => { void toggleHubBotMemory(mem, toggle, item); });
  acts.append(toggle);
  const del = el('button', 'danger');
  del.type = 'button';
  del.setAttribute('aria-label', t('이 규칙 삭제', 'Delete this rule'));
  del.append(createKubaiIcon('trash', { size: 'sm' }), el('span', 'kub-lbl', t('삭제', 'Delete')));
  del.addEventListener('click', () => { void deleteHubBotMemory(mem); });
  acts.append(del);
  item.append(acts);
  host.append(item);
 }
}
async function loadHubBotSkills(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotSkillsLoading) return;
 if (!force && hubBotSkillsCache.length) { renderHubBotSkills(); return; }
 hubBotSkillsLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/skills');
  hubBotSkillsAvailable = res != null;
  if (res != null) {
   hubBotSkillsCache = hubBotSkillList(res);
   hubBotEnabledSkillsCache = hubBotEnabledSkillIds(res, hubBotSkillsCache.filter(s => s.enabled).map(s => s.id));
  }
 } catch {} finally {
  hubBotSkillsLoading = false;
 }
 renderHubBotSkills();
}
function renderHubBotSkills() {
 const section = $('hubbotSkillsSection');
 const host = $('hubbotSkillsList');
 const count = $('hubbotSkillsCount');
 if (!section || !host) return;
 if (!hubBotSkillsAvailable) {
  section.hidden = true;
  return;
 }
 section.hidden = false;
 host.replaceChildren();
 const enabled = new Set(hubBotEnabledSkillsCache);
 if (count) count.textContent = enabled.size + '/' + hubBotSkillsCache.length;
 if (!hubBotSkillsCache.length) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 기본 탑재 스킬 정보를 제공하지 않습니다.', 'This hub does not expose built-in skill settings.')));
  return;
 }
 for (const skill of hubBotSkillsCache) {
  const row = el('label', 'hubbot-toggle-row');
  const body = el('span');
  const head = el('span', 'hubbot-ops-badges');
  head.append(el('strong', 'hubbot-card-title', skill.name), el('span', 'hubbot-ops-badge', hubBotSkillLicensePill(skill.license)));
  body.append(head);
  if (skill.summary) body.append(el('br'), el('span', 'hubbot-key-hint', skill.summary));
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.checked = enabled.has(skill.id);
  input.dataset.skillId = skill.id;
  input.setAttribute('aria-label', skill.name);
  input.addEventListener('change', () => { void toggleHubBotSkill(skill, input); });
  row.append(body, input);
  host.append(row);
 }
}
async function toggleHubBotSkill(skill, input) {
 if (!skill || !skill.id) return;
 if (hubBotSkillsSaving) {
  if (input) input.checked = !input.checked;
  return;
 }
 const previous = hubBotEnabledSkillsCache.slice();
 const next = new Set(previous);
 if (input && input.checked) next.add(skill.id);
 else next.delete(skill.id);
 hubBotSkillsSaving = true;
 if (input) input.disabled = true;
 status('hubbotSkillsStatus', '', 'success');
 try {
  const res = await api('/api/hubbot/skills', { method: 'PUT', body: JSON.stringify({ enabled_skills: Array.from(next) }) });
  const list = hubBotSkillList(res);
  if (list.length) hubBotSkillsCache = list;
  hubBotEnabledSkillsCache = hubBotEnabledSkillIds(res, Array.from(next));
  hubBotSkillsCache = hubBotSkillsCache.map(s => ({ ...s, enabled: hubBotEnabledSkillsCache.indexOf(s.id) >= 0 }));
  status('hubbotSkillsStatus', t('스킬 설정을 저장했습니다.', 'Skill settings saved.'), 'success');
 } catch (error) {
  hubBotEnabledSkillsCache = previous;
  if (isHubBotEndpointMissing(error)) {
   hubBotSkillsAvailable = false;
  } else {
   status('hubbotSkillsStatus', error && error.message ? error.message : t('스킬 설정을 저장하지 못했습니다.', 'Could not save skill settings.'), 'error');
  }
 } finally {
  hubBotSkillsSaving = false;
  if (input) input.disabled = false;
  renderHubBotSkills();
 }
}
async function loadHubBotDreamHistory(force = false) {
 if (!hubBotSnapshot()) return;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/dream/history');
  hubBotDreamAvailable = res != null;
  if (res != null) {
   const src = hubBotPlainObject(res) || {};
   const runs = Array.isArray(res) ? res : (Array.isArray(src.runs) ? src.runs : (Array.isArray(src.dreams) ? src.dreams : []));
   const latest = runs.length ? hubBotPlainObject(runs[0]) : null;
   if (latest) {
    hubBotDreamLastRun = latest;
    hubBotDreamSummaryCache = text(latest.summary).trim() || hubBotDreamSummaryText(latest);
   }
  }
 } catch {
  hubBotDreamAvailable = false;
 }
 renderHubBotDreamBar();
}
function hubBotDreamTimestampText(value) {
 const ms = Number(value);
 if (!Number.isFinite(ms) || ms <= 0) return '';
 try { return new Date(ms).toLocaleString(); } catch { return ''; }
}
function renderHubBotDreamBar() {
 const bar = $('hubbotDreamBar');
 if (!bar) return;
 if (!hubBotDreamAvailable) {
  bar.hidden = true;
  return;
 }
 bar.hidden = false;
 const state = $('hubbotDreamState');
 const summaryEl = $('hubbotDreamSummary');
 const hb = hubBotSnapshot() || {};
 const lastAt = hubBotCount(hb.last_dream_at) || hubBotCount(hubBotDreamLastRun && hubBotDreamLastRun.created_at);
 const summary = hubBotDreamSummaryCache || (hubBotDreamLastRun ? hubBotDreamSummaryText(hubBotDreamLastRun) : '');
 const when = hubBotDreamTimestampText(lastAt);
 if (state) {
  if (hubBotDreamRunning) state.textContent = t('실행 중…', 'Running…');
  else state.textContent = lastAt ? hubBotDreamTimestampText(lastAt) : t('대기', 'Idle');
 }
 if (summaryEl) {
  if (hubBotDreamRunning) summaryEl.textContent = t('기억을 통합하는 중입니다…', 'Consolidating memories…');
  else if (summary) summaryEl.textContent = summary + (when ? ' · ' + when : '');
  else if (when) summaryEl.textContent = t('최근 기억 통합: ', 'Last dream run: ') + when;
  else summaryEl.textContent = t('아직 실행 기록이 없습니다. 지금 기억 통합을 실행하면 중복 규칙과 모순이 정리됩니다.', 'No runs yet. Run dream consolidation to merge duplicates and surface contradictions.');
 }
}
async function runHubBotDream(dryRun) {
 if (hubBotDreamRunning) return;
 const runBtn = $('hubbotRunDreamBtn');
 const dryBtn = $('hubbotDryRunDreamBtn');
 hubBotDreamRunning = true;
 for (const btn of [runBtn, dryBtn]) {
  if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 }
 renderHubBotDreamBar();
 try {
  let res = null;
  try {
   res = await api('/api/hubbot/dream', { method: 'POST', body: JSON.stringify({ dry_run: dryRun === true }) });
  } catch (error) {
   if (!isHubBotEndpointMissing(error)) throw error;
  }
  if (!res) {
   hubBotDreamAvailable = false;
   renderHubBotDreamBar();
   showToast(t('이 허브는 기억 통합을 지원하지 않습니다.', 'This hub does not support dream consolidation.'), 'warn');
   return;
  }
  const dream = hubBotPlainObject(res.dream) || hubBotPlainObject(res.data && res.data.dream) || res;
  hubBotDreamLastRun = hubBotPlainObject(dream);
  hubBotDreamSummaryCache = text(dream.summary).trim() || hubBotDreamSummaryText(dream);
  renderHubBotDreamBar();
  showToast(dryRun === true ? t('미리보기를 마쳤습니다.', 'Preview complete.') : t('기억 통합을 마쳤습니다.', 'Dream cycle complete.'), 'success');
  if (dryRun !== true) {
   await refresh();
   hubBotMemoriesCache = [];
   hubBotEvolutionsCache = [];
   await loadHubBotMemories(true);
   await loadHubBotEvolutions(true);
  }
 } catch (error) {
  showToast(error && error.message ? error.message : t('기억 통합에 실패했습니다.', 'Dream cycle failed.'), 'error');
 } finally {
  hubBotDreamRunning = false;
  for (const btn of [runBtn, dryBtn]) {
   if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  }
  renderHubBotDreamBar();
 }
}
async function loadHubBotEvolutions(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotEvolutionsLoading) return;
 if (!force && hubBotEvolutionsCache.length) { renderHubBotEvolutions(); return; }
 hubBotEvolutionsLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/evolutions');
  hubBotEvolutionsAvailable = res != null;
  if (res != null) hubBotEvolutionsCache = hubBotEvolutionList(res);
 } catch {} finally {
  hubBotEvolutionsLoading = false;
 }
 renderHubBotEvolutions();
}
function hubBotEvolutionActionButton(evo, decision, label, primary) {
 const btn = el('button', primary ? 'primary' : '', label);
 btn.type = 'button';
 btn.setAttribute('aria-label', label + ' · ' + (evo.component || evo.id));
 btn.addEventListener('click', () => { void decideHubBotEvolution(evo, decision, btn); });
 return btn;
}
function renderHubBotEvolutions() {
 const section = $('hubbotEvolutionsSection');
 const host = $('hubbotEvolutionsList');
 const count = $('hubbotEvolutionsCount');
 if (!section || !host) return;
 if (!hubBotEvolutionsAvailable) {
  section.hidden = true;
  return;
 }
 section.hidden = false;
 host.replaceChildren();
 if (count) count.textContent = String(hubBotEvolutionsCache.length);
 if (!hubBotEvolutionsCache.length) {
  host.append(el('p', 'hubbot-ops-empty', t('아직 자기진화 제안이 없습니다.', 'No self-evolution proposals yet.')));
  return;
 }
 for (const evo of hubBotEvolutionsCache) {
  const item = el('div', 'hubbot-ops-item' + (evo.status === 'pruned' ? ' is-inactive' : ''));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', evo.component || evo.id));
  const badges = el('div', 'hubbot-ops-badges');
  const tone = evo.status === 'accepted' ? 'st-done' : (evo.status === 'rejected' ? 'st-cancelled' : 'st-draft');
  badges.append(el('span', 'hubbot-ops-badge ' + tone, hubBotEvolutionStatusLabel(evo.status)));
  if (evo.hypothesis_hash) badges.append(el('span', 'hubbot-ops-badge is-muted', clipText(evo.hypothesis_hash, 12)));
  head.append(badges);
  item.append(head);
  if (evo.hypothesis) item.append(el('p', 'hubbot-ops-rule', evo.hypothesis));
  if (evo.diff_summary) item.append(el('p', 'hubbot-ops-rule', evo.diff_summary));
  if (evo.critic_note) item.append(el('p', 'hubbot-card-note', evo.critic_note));
  const acts = el('div', 'hubbot-ops-acts');
  if (evo.status === 'proposed') {
   acts.append(
    hubBotEvolutionActionButton(evo, 'accept', t('승인', 'Approve'), true),
    hubBotEvolutionActionButton(evo, 'reject', t('거절', 'Reject'), false),
   );
  } else if (evo.status === 'accepted') {
   acts.append(hubBotEvolutionActionButton(evo, 'prune', t('정리', 'Prune'), false));
  }
  if (acts.childNodes.length) item.append(acts);
  host.append(item);
 }
}
async function decideHubBotEvolution(evo, decision, btn) {
 if (!evo || !evo.id || hubBotEvolutionDeciding) return;
 if (['accept', 'reject', 'prune'].indexOf(decision) < 0) return;
 hubBotEvolutionDeciding = true;
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotEvolutionsStatus', '', 'success');
 try {
  let res = null;
  try {
   res = await api('/api/hubbot/evolutions/' + encodeURIComponent(evo.id) + '/decide', { method: 'POST', body: JSON.stringify({ decision }) });
  } catch (error) {
   if (!isHubBotEndpointMissing(error)) throw error;
  }
  if (!res) {
   hubBotEvolutionsAvailable = false;
   renderHubBotEvolutions();
   return;
  }
  status('hubbotEvolutionsStatus', t('제안 상태를 바꿨습니다.', 'Evolution updated.'), 'success');
  hubBotEvolutionsCache = [];
  hubBotMemoriesCache = [];
  await loadHubBotEvolutions(true);
  await loadHubBotMemories(true);
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotEvolutionsAvailable = false;
   renderHubBotEvolutions();
  } else {
   status('hubbotEvolutionsStatus', error && error.message ? error.message : t('제안을 바꾸지 못했습니다.', 'Could not update evolution.'), 'error');
  }
 } finally {
  hubBotEvolutionDeciding = false;
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function loadHubBotMissions(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotMissionsLoading) return;
 if (!force && hubBotMissionsCache.length) return;
 hubBotMissionsLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/missions');
  hubBotMissionsAvailable = res != null;
  if (res != null) hubBotMissionsCache = hubBotMissionList(res);
 } catch {} finally {
  hubBotMissionsLoading = false;
 }
 renderHubBotMissions();
 renderHubBotNeedsYouBar();
}
async function planHubBotMission() {
 const goalEl = $('hubbotMissionGoal');
 const goal = goalEl ? goalEl.value.trim() : '';
 if (!goal) {
  status('hubbotMissionStatus', t('목표를 입력해 주세요.', 'Enter a goal.'), 'error');
  return;
 }
 const btn = $('hubbotMissionPlanBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotMissionStatus', t('계획을 만드는 중…', 'Planning…'), 'success');
 try {
  await api('/api/hubbot/missions', { method: 'POST', body: JSON.stringify({ goal, auto_plan: true }) });
  if (goalEl) goalEl.value = '';
  hubBotMissionsCache = [];
  await loadHubBotMissions(true);
  status('hubbotMissionStatus', t('미션 계획을 만들었습니다.', 'Mission plan created.'), 'success');
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotMissionsAvailable = false;
   renderHubBotMissions();
   status('hubbotMissionStatus', t('이 허브는 미션을 지원하지 않습니다.', 'This hub does not support missions.'), 'error');
  } else {
   status('hubbotMissionStatus', error && error.message ? error.message : t('미션 계획을 만들지 못했습니다.', 'Could not create the mission plan.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function runHubBotMissionAction(mem, action) {
 if (!mem || !mem.id) return;
 const path = '/api/hubbot/missions/' + encodeURIComponent(mem.id) + '/' + action;
 try {
  await api(path, { method: 'POST', body: '{}' });
  hubBotMissionsCache = [];
  await loadHubBotMissions(true);
  status('hubbotMissionStatus', action === 'launch' ? t('미션을 실행했습니다.', 'Mission launched.') : t('미션을 취소했습니다.', 'Mission cancelled.'), 'success');
 } catch (error) {
  status('hubbotMissionStatus', error && error.message ? error.message : t('미션을 바꾸지 못했습니다.', 'Could not update the mission.'), 'error');
 }
}
function renderHubBotMissions() {
 const host = $('hubbotMissionList');
 if (!host) return;
 host.replaceChildren();
 if (!hubBotMissionsAvailable) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 미션을 지원하지 않습니다. 연결된 허브를 업데이트하면 사용할 수 있습니다.', 'This hub does not support missions. Update the connected hub to use them.')));
  return;
 }
 if (!hubBotMissionsCache.length) {
  host.append(el('p', 'hubbot-ops-empty', t('아직 미션이 없습니다. 목표를 입력해 첫 미션을 계획해 보세요.', 'No missions yet. Enter a goal to plan the first mission.')));
  return;
 }
 for (const mission of hubBotMissionsCache) {
  const item = el('div', 'hubbot-ops-item');
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', mission.goal || mission.id));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge st-' + mission.status, hubBotMissionStatusLabel(mission.status)));
  if (mission.total_count || mission.steps.length) {
   badges.append(el('span', 'hubbot-ops-badge', t('진행 ' + mission.done_count + '/' + (mission.total_count || mission.steps.length), mission.done_count + '/' + (mission.total_count || mission.steps.length) + ' done')));
  }
  head.append(badges);
  item.append(head);
  if (mission.steps.length) {
   const list = el('ul', 'hubbot-ops-steps');
   for (const step of mission.steps) {
    const li = el('li', 'hubbot-ops-step');
    li.append(el('span', 'hubbot-ops-step-title', step.title || step.id));
    if (step.bot_id) li.append(el('span', 'hubbot-ops-step-bot', step.bot_id));
    if (step.status) li.append(el('span', 'hubbot-ops-badge is-muted', hubBotMissionStatusLabel(step.status)));
    list.append(li);
   }
   item.append(list);
  }
  const acts = el('div', 'hubbot-ops-acts');
  if (mission.status === 'draft') {
   const launch = el('button', 'primary');
   launch.type = 'button';
   launch.append(createKubaiIcon('play', { size: 'sm' }), el('span', 'kub-lbl', t('실행', 'Launch')));
   launch.addEventListener('click', () => { launch.disabled = true; void runHubBotMissionAction(mission, 'launch'); });
   acts.append(launch);
  }
  if (mission.status === 'draft' || mission.status === 'running') {
   const cancel = el('button', 'danger');
   cancel.type = 'button';
   cancel.append(createKubaiIcon('stop', { size: 'sm' }), el('span', 'kub-lbl', t('취소', 'Cancel')));
   cancel.addEventListener('click', () => { cancel.disabled = true; void runHubBotMissionAction(mission, 'cancel'); });
   acts.append(cancel);
  }
  if (acts.childNodes.length) item.append(acts);
  host.append(item);
 }
}
// --- HubBot routines: scheduled self-check routines (start) ---
const HUBBOT_ROUTINE_KINDS = ['interval', 'daily', 'weekly'];
const HUBBOT_ROUTINE_NOTIFY_POLICIES = ['changes_only', 'always', 'on_blocker'];
const HUBBOT_ROUTINE_DAY_KO = ['일', '월', '화', '수', '목', '금', '토'];
const HUBBOT_ROUTINE_DAY_EN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const HUBBOT_ROUTINE_DEFAULT_INTERVAL = 120;
let hubBotRoutinesCache = [];
let hubBotRoutinesAvailable = true;
let hubBotRoutinesLoading = false;
function hubBotRoutineTimeValue(value) {
 const raw = text(value).trim();
 return /^([01]\d|2[0-3]):[0-5]\d$/.test(raw) ? raw : '09:00';
}
function hubBotClampRoutineInterval(value) {
 const n = Number(value);
 if (!Number.isFinite(n) || n <= 0) return HUBBOT_ROUTINE_DEFAULT_INTERVAL;
 return Math.min(10080, Math.max(5, Math.round(n)));
}
function hubBotRoutineTimezoneValue() {
 try {
  const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
  const configured = text(cfg.user_timezone).trim() || text(cfg.resolved_timezone).trim();
  if (configured) return configured;
 } catch {}
 try {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) return text(zone).trim();
 } catch {}
 return 'UTC';
}
function usageReceiptNumber(value, integerOnly = true) {
 const n = typeof value === 'number' ? value : (typeof value === 'string' && value.trim() !== '' ? Number(value) : Number.NaN);
 if (!Number.isFinite(n) || n < 0) return null;
 if (integerOnly && !Number.isSafeInteger(n)) return null;
 return n;
}
function usageReceiptText(value) {
 const out = text(value).trim();
 return out || null;
}
function normalizeUsageReceipt(raw) {
 const src = hubBotPlainObject(raw);
 if (!src) return null;
 const nested = hubBotPlainObject(src.receipt);
 const keys = ['input_tokens', 'output_tokens', 'total_tokens', 'tool_calls', 'duration_ms', 'provider', 'model', 'cost_usd', 'cost_status'];
 const valueOf = key => {
  if (nested && Object.prototype.hasOwnProperty.call(nested, key)) return nested[key];
  return Object.prototype.hasOwnProperty.call(src, key) ? src[key] : undefined;
 };
 const present = keys.some(key => {
  const value = valueOf(key);
  return value !== undefined && value !== null && !(typeof value === 'string' && value.trim() === '');
 });
 if (!present) return null;
 const rawCost = valueOf('cost_usd');
 const cost = typeof rawCost === 'number' ? rawCost : (typeof rawCost === 'string' && rawCost.trim() !== '' ? Number(rawCost) : Number.NaN);
 const costStatus = text(valueOf('cost_status')).trim().toLowerCase();
 const validKnownCost = costStatus === 'known' && Number.isFinite(cost) && cost >= 0;
 return {
  input_tokens: usageReceiptNumber(valueOf('input_tokens')),
  output_tokens: usageReceiptNumber(valueOf('output_tokens')),
  total_tokens: usageReceiptNumber(valueOf('total_tokens')),
  tool_calls: usageReceiptNumber(valueOf('tool_calls')),
  duration_ms: usageReceiptNumber(valueOf('duration_ms')),
  provider: usageReceiptText(valueOf('provider')),
  model: usageReceiptText(valueOf('model')),
  cost_usd: validKnownCost ? cost : null,
  cost_status: validKnownCost ? 'known' : 'unknown',
 };
}
function formatUsageReceiptBadge(receipt, isKo) {
 const src = hubBotPlainObject(receipt);
 if (!src) return '';
 const ko = isKo === true;
 const parts = [];
 const inputTokens = usageReceiptNumber(src.input_tokens);
 const outputTokens = usageReceiptNumber(src.output_tokens);
 const totalTokens = usageReceiptNumber(src.total_tokens);
 if (inputTokens !== null && outputTokens !== null) parts.push((ko ? '토큰 ' : 'tokens ') + inputTokens + '/' + outputTokens);
 else if (totalTokens !== null) parts.push((ko ? '토큰 ' : 'tokens ') + totalTokens);
 else parts.push(ko ? '토큰 미제공' : 'Tokens unknown');
 const toolCalls = usageReceiptNumber(src.tool_calls);
 if (toolCalls !== null) parts.push((ko ? '도구 ' : 'tools ') + toolCalls);
 const durationMs = usageReceiptNumber(src.duration_ms);
 if (durationMs !== null) {
  parts.push(durationMs >= 1000 ? ((durationMs / 1000).toFixed(durationMs % 1000 === 0 ? 0 : 1) + 's') : (durationMs + 'ms'));
 }
 const model = usageReceiptText(src.model);
 if (model) parts.push(model);
 const rawCost = src.cost_usd;
 const cost = typeof rawCost === 'number' ? rawCost : (typeof rawCost === 'string' && rawCost.trim() !== '' ? Number(rawCost) : Number.NaN);
 const validKnownCost = text(src.cost_status).trim().toLowerCase() === 'known' && Number.isFinite(cost) && cost >= 0;
 parts.push(validKnownCost ? ('$' + cost.toFixed(4)) : (ko ? '비용 미제공' : 'Cost unknown'));
 return parts.join(' · ');
}
function normalizeHubBotRoutineRun(raw) {
 const src = hubBotPlainObject(raw) || {};
 const receipt = normalizeUsageReceipt(src) || {
  input_tokens: null,
  output_tokens: null,
  total_tokens: null,
  tool_calls: null,
  duration_ms: null,
  provider: null,
  model: null,
  cost_usd: null,
  cost_status: null,
 };
 return {
  id: text(src.id || src.run_id).trim(),
  routine_id: text(src.routine_id).trim(),
  trigger: text(src.trigger).trim() || 'schedule',
  status: text(src.status).trim().toLowerCase(),
  notified: src.notified === true,
  actions: Array.isArray(src.actions) ? src.actions.map(text).filter(Boolean) : [],
  summary: text(src.summary).trim(),
  started_at: text(src.started_at).trim(),
  finished_at: text(src.finished_at).trim(),
  ...receipt,
 };
}
function normalizeHubBotRoutine(raw, fallbackId = '') {
 const src = hubBotPlainObject(raw) || {};
 const kindRaw = text(src.schedule_kind || src.kind || src.schedule).trim().toLowerCase();
 const kind = HUBBOT_ROUTINE_KINDS.indexOf(kindRaw) >= 0 ? kindRaw : 'interval';
 const notifyRaw = text(src.notify_policy || src.notify).trim().toLowerCase();
 const notify = HUBBOT_ROUTINE_NOTIFY_POLICIES.indexOf(notifyRaw) >= 0 ? notifyRaw : 'changes_only';
 const rawDays = Array.isArray(src.days_of_week) ? src.days_of_week : (Array.isArray(src.days) ? src.days : []);
 const days = [];
 for (const day of rawDays) {
  const n = Number(day);
  if (!Number.isFinite(n) || n < 0 || n > 6) continue;
  const value = Math.floor(n);
  if (days.indexOf(value) < 0) days.push(value);
 }
 const statusRaw = text(src.status || src.state).trim().toLowerCase();
 const recentRuns = Array.isArray(src.recent_runs) ? src.recent_runs.map(normalizeHubBotRoutineRun).filter(run => Boolean(run.id || run.started_at || run.finished_at || run.summary)) : [];
 return {
  id: text(src.id || src.routine_id || fallbackId).trim(),
  title: text(src.title || src.name).trim(),
  prompt: text(src.prompt || src.request || src.instruction).trim(),
  schedule_kind: kind,
  interval_minutes: hubBotCount(src.interval_minutes) || HUBBOT_ROUTINE_DEFAULT_INTERVAL,
  time_of_day: hubBotRoutineTimeValue(src.time_of_day || src.at),
  days_of_week: days,
  timezone: text(src.timezone || src.tz).trim() || 'Asia/Seoul',
  notify_policy: notify,
  allow_bot_outreach: src.allow_bot_outreach !== false && src.allowBotOutreach !== false,
  quiet_hours_start: text(src.quiet_hours_start).trim(),
  quiet_hours_end: text(src.quiet_hours_end).trim(),
  enabled: src.enabled !== false && src.paused !== true,
  status: statusRaw,
  running: src.running === true || statusRaw === 'running',
  error: text(src.error || src.last_error).trim(),
  next_run_at: text(src.next_run_at || src.nextRunAt).trim(),
  last_run_at: text(src.last_run_at || src.lastRunAt).trim(),
  last_status: text(src.last_status || src.last_run_status).trim().toLowerCase(),
  last_summary: text(src.last_summary || src.last_result || src.last_output).trim(),
  recent_runs: recentRuns,
 };
}
function hubBotRoutineList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.routines) ? src.routines : (Array.isArray(src.items) ? src.items : (Array.isArray(src.data) ? src.data : []))) : []);
 const routines = [];
 for (let i = 0; i < list.length; i += 1) {
  const routine = normalizeHubBotRoutine(list[i], 'routine-' + i);
  if (!routine.title && !routine.prompt) continue;
  routines.push(routine);
 }
 return routines;
}
function hubBotRoutineFromResponse(res) {
 const src = hubBotPlainObject(res) || {};
 const nested = hubBotPlainObject(src.routine);
 return nested ? normalizeHubBotRoutine(nested) : null;
}
function hubBotRoutineRunFromResponse(res) {
 const src = hubBotPlainObject(res) || {};
 const run = hubBotPlainObject(src.run);
 return run ? normalizeHubBotRoutineRun(run) : null;
}
function hubBotRoutineTimezoneLabel(value) {
 const zone = text(value).trim();
 if (!zone) return 'KST';
 if (/seoul|kst/i.test(zone)) return 'KST';
 return zone;
}
function hubBotRoutineIntervalText(minutes) {
 const mins = hubBotClampRoutineInterval(minutes);
 if (mins % 60 === 0) {
  const hours = Math.round(mins / 60);
  return t(hours + '시간마다', 'every ' + hours + (hours === 1 ? ' hour' : ' hours'));
 }
 return t(mins + '분마다', 'every ' + mins + ' minutes');
}
function hubBotRoutineWeekdayText(days) {
 const list = Array.isArray(days) ? days : [];
 const ko = list.map(d => HUBBOT_ROUTINE_DAY_KO[d]).filter(Boolean).join('·');
 const en = list.map(d => HUBBOT_ROUTINE_DAY_EN[d]).filter(Boolean).join('·');
 if (!ko) return '';
 return t(ko, en);
}
function hubBotRoutineScheduleText(routine) {
 const r = routine || {};
 const zone = hubBotRoutineTimezoneLabel(r.timezone);
 const time = hubBotRoutineTimeValue(r.time_of_day);
 if (r.schedule_kind === 'daily') return t('매일 ' + time + ' · ' + zone, 'Daily at ' + time + ' · ' + zone);
 if (r.schedule_kind === 'weekly') {
  const weekdays = hubBotRoutineWeekdayText(r.days_of_week) || hubBotRoutineWeekdayText([1]);
  return t('매주 ' + weekdays + ' ' + time + ' · ' + zone, 'Weekly on ' + weekdays + ' at ' + time + ' · ' + zone);
 }
 return hubBotRoutineIntervalText(r.interval_minutes) + ' · ' + zone;
}
function hubBotRoutineNotifyLabel(policy) {
 if (policy === 'always') return t('항상 보고', 'Always report');
 if (policy === 'on_blocker') return t('막힘 시만', 'Blockers only');
 return t('변경·막힘 시만', 'Changes & blockers');
}
function hubBotRoutineStatusKey(routine) {
 const r = routine || {};
 if (r.running) return 'running';
 if (r.error || r.status === 'error' || r.status === 'failed') return 'error';
 if (r.enabled === false) return 'paused';
 return 'active';
}
function hubBotRoutineStatusLabel(key) {
 if (key === 'running') return t('실행 중', 'Running');
 if (key === 'error') return t('오류', 'Error');
 if (key === 'paused') return t('일시정지', 'Paused');
 return t('활성', 'Active');
}
function hubBotRoutineDateTimeText(value) {
 const ms = Date.parse(text(value).trim());
 if (!Number.isFinite(ms)) return '';
 const at = new Date(ms);
 const pad = n => String(n).padStart(2, '0');
 return (at.getMonth() + 1) + '/' + at.getDate() + ' ' + pad(at.getHours()) + ':' + pad(at.getMinutes());
}
function hubBotRoutineNextRunText(routine) {
 const r = routine || {};
 const stamp = hubBotRoutineDateTimeText(r.next_run_at);
 if (!stamp) return t('다음 실행: 아직 없음', 'Next run: not scheduled');
 return t('다음 실행: ' + stamp, 'Next run: ' + stamp);
}
function hubBotRoutineLastStatusLabel(value) {
 const key = text(value).trim().toLowerCase();
 if (key === 'ok' || key === 'success' || key === 'succeeded' || key === 'done' || key === 'completed') return t('성공', 'Succeeded');
 if (key === 'error' || key === 'failed' || key === 'failure') return t('오류', 'Failed');
 if (key === 'skipped' || key === 'quiet' || key === 'suppressed') return t('건너뜀', 'Skipped');
 if (key === 'running') return t('진행 중', 'Running');
 return t('기록 없음', 'No record');
}
function hubBotRoutineLastRunText(routine) {
 const r = routine || {};
 if (!r.last_run_at && !r.last_status && !r.last_summary) return '';
 const state = r.last_status ? hubBotRoutineLastStatusLabel(r.last_status) : t('기록 없음', 'No record');
 const stamp = hubBotRoutineDateTimeText(r.last_run_at);
 const summary = clipText(r.last_summary, 120);
 const head = t('최근 실행: ', 'Last run: ') + state + (stamp ? ' · ' + stamp : '');
 return summary ? head + ' · ' + summary : head;
}
function syncHubBotRoutineKindUi() {
 const kindEl = $('hubbotRoutineKind');
 const kind = kindEl ? text(kindEl.value).trim() : 'interval';
 const intervalRow = $('hubbotRoutineIntervalRow');
 const timeRow = $('hubbotRoutineTimeRow');
 const daysRow = $('hubbotRoutineDaysRow');
 if (intervalRow) intervalRow.hidden = kind !== 'interval';
 if (timeRow) timeRow.hidden = kind === 'interval';
 if (daysRow) daysRow.hidden = kind !== 'weekly';
}
function hubBotRoutineSelectedDays() {
 const host = $('hubbotRoutineDays');
 if (!host || typeof host.querySelectorAll !== 'function') return [];
 const picked = [];
 for (const input of host.querySelectorAll('input[type="checkbox"]')) {
  if (!input.checked) continue;
  const day = Number(input.value);
  if (Number.isFinite(day) && day >= 0 && day <= 6) picked.push(Math.floor(day));
 }
 return picked;
}
function focusHubBotRoutineTitle() {
 const input = $('hubbotRoutineTitle');
 if (input && typeof input.focus === 'function') input.focus();
}
async function loadHubBotRoutines(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotRoutinesLoading) return;
 if (!force && hubBotRoutinesCache.length) { renderHubBotRoutines(); return; }
 hubBotRoutinesLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/routines');
  hubBotRoutinesAvailable = res != null;
  if (res != null) hubBotRoutinesCache = hubBotRoutineList(res);
 } catch {} finally {
  hubBotRoutinesLoading = false;
 }
 renderHubBotRoutines();
 renderHubBotNeedsYouBar();
}
async function createHubBotRoutine() {
 const titleEl = $('hubbotRoutineTitle');
 const promptEl = $('hubbotRoutinePrompt');
 const kindEl = $('hubbotRoutineKind');
 const intervalEl = $('hubbotRoutineInterval');
 const timeEl = $('hubbotRoutineTime');
 const notifyEl = $('hubbotRoutineNotify');
 const outreachEl = $('hubbotRoutineOutreach');
 const quietStartEl = $('hubbotRoutineQuietStart');
 const quietEndEl = $('hubbotRoutineQuietEnd');
 const title = titleEl ? titleEl.value.trim() : '';
 const prompt = promptEl ? promptEl.value.trim() : '';
 const kindRaw = kindEl ? text(kindEl.value).trim().toLowerCase() : 'interval';
 const kind = HUBBOT_ROUTINE_KINDS.indexOf(kindRaw) >= 0 ? kindRaw : 'interval';
 if (!prompt) {
  status('hubbotRoutineStatus', t('요청 내용을 입력해 주세요.', 'Enter the routine request.'), 'error');
  if (promptEl && typeof promptEl.focus === 'function') promptEl.focus();
  return;
 }
 const days = hubBotRoutineSelectedDays();
 if (kind === 'weekly' && !days.length) {
  status('hubbotRoutineStatus', t('실행할 요일을 하나 이상 선택해 주세요.', 'Select at least one weekday.'), 'error');
  return;
 }
 const notifyRaw = notifyEl ? text(notifyEl.value).trim().toLowerCase() : 'changes_only';
 const payload = {
  title: title || clipText(prompt, 40),
  prompt,
  schedule_kind: kind,
  interval_minutes: hubBotClampRoutineInterval(intervalEl ? intervalEl.value : HUBBOT_ROUTINE_DEFAULT_INTERVAL),
  time_of_day: hubBotRoutineTimeValue(timeEl ? timeEl.value : ''),
  days_of_week: kind === 'weekly' ? days : [],
  timezone: hubBotRoutineTimezoneValue(),
  notify_policy: HUBBOT_ROUTINE_NOTIFY_POLICIES.indexOf(notifyRaw) >= 0 ? notifyRaw : 'changes_only',
  allow_bot_outreach: outreachEl ? outreachEl.checked !== false : true,
  quiet_hours_start: quietStartEl ? text(quietStartEl.value).trim() : '',
  quiet_hours_end: quietEndEl ? text(quietEndEl.value).trim() : '',
  enabled: true,
 };
 const btn = $('hubbotRoutineCreateBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotRoutineStatus', t('루틴을 만드는 중…', 'Creating the routine…'), 'success');
 try {
  const res = await api('/api/hubbot/routines', { method: 'POST', body: JSON.stringify(payload) });
  const created = hubBotRoutineFromResponse(res);
  if (created) hubBotRoutinesCache = [created].concat(hubBotRoutinesCache.filter(r => r.id !== created.id));
  if (titleEl) titleEl.value = '';
  if (promptEl) promptEl.value = '';
  hubBotRoutinesAvailable = true;
  renderHubBotRoutines();
  renderHubBotNeedsYouBar();
  status('hubbotRoutineStatus', t('루틴을 추가했습니다.', 'Routine added.'), 'success');
  focusHubBotRoutineTitle();
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotRoutinesAvailable = false;
   renderHubBotRoutines();
   status('hubbotRoutineStatus', t('이 허브는 루틴을 지원하지 않습니다.', 'This hub does not support routines.'), 'error');
  } else {
   status('hubbotRoutineStatus', error && error.message ? error.message : t('루틴을 추가하지 못했습니다.', 'Could not add the routine.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function runHubBotRoutine(routine, btn) {
 if (!routine || !routine.id) return;
 status('hubbotRoutineStatus', t('루틴을 실행하는 중…', 'Running the routine…'), 'success');
 try {
  const res = await api('/api/hubbot/routines/' + encodeURIComponent(routine.id) + '/run', { method: 'POST', body: JSON.stringify({}) });
  const updated = hubBotRoutineFromResponse(res);
  const run = hubBotRoutineRunFromResponse(res);
  const idx = hubBotRoutinesCache.findIndex(r => r.id === routine.id);
  if (idx >= 0 && updated) hubBotRoutinesCache[idx] = { ...hubBotRoutinesCache[idx], ...updated };
  if (idx >= 0 && run) {
   const target = hubBotRoutinesCache[idx];
   target.last_status = text(run.status || run.last_status || target.last_status).trim().toLowerCase();
   target.last_summary = text(run.summary || run.last_summary || run.output || target.last_summary).trim();
   target.last_run_at = text(run.created_at || run.ran_at || run.started_at || new Date().toISOString()).trim();
   const priorRuns = Array.isArray(target.recent_runs) ? target.recent_runs : [];
   target.recent_runs = [run].concat(priorRuns.filter(entry => entry && entry.id !== run.id)).slice(0, 20);
  }
  renderHubBotRoutines();
  status('hubbotRoutineStatus', t('루틴을 실행했습니다.', 'Routine ran.'), 'success');
 } catch (error) {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  if (isHubBotEndpointMissing(error)) {
   hubBotRoutinesAvailable = false;
   renderHubBotRoutines();
   status('hubbotRoutineStatus', t('이 허브는 루틴 실행을 지원하지 않습니다.', 'This hub does not support running routines.'), 'error');
  } else {
   status('hubbotRoutineStatus', error && error.message ? error.message : t('루틴을 실행하지 못했습니다.', 'Could not run the routine.'), 'error');
  }
 }
}
async function toggleHubBotRoutine(routine, btn) {
 if (!routine || !routine.id) return;
 const next = !routine.enabled;
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/routines/' + encodeURIComponent(routine.id), { method: 'PATCH', body: JSON.stringify({ enabled: next }) });
  const updated = hubBotRoutineFromResponse(res);
  const idx = hubBotRoutinesCache.findIndex(r => r.id === routine.id);
  if (idx >= 0) {
   if (updated) hubBotRoutinesCache[idx] = { ...hubBotRoutinesCache[idx], ...updated };
   else hubBotRoutinesCache[idx].enabled = next;
  }
  renderHubBotRoutines();
  status('hubbotRoutineStatus', next ? t('루틴을 다시 켰습니다.', 'Routine resumed.') : t('루틴을 일시정지했습니다.', 'Routine paused.'), 'success');
 } catch (error) {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  if (isHubBotEndpointMissing(error)) {
   hubBotRoutinesAvailable = false;
   renderHubBotRoutines();
   status('hubbotRoutineStatus', t('이 허브는 루틴을 지원하지 않습니다.', 'This hub does not support routines.'), 'error');
  } else {
   status('hubbotRoutineStatus', error && error.message ? error.message : t('루틴 상태를 바꾸지 못했습니다.', 'Could not update the routine.'), 'error');
  }
 }
}
async function deleteHubBotRoutine(routine) {
 if (!routine || !routine.id) return;
 const label = routine.title || routine.id;
 const confirmed = window.confirm(t('"' + label + '" 루틴을 삭제할까요? 예약된 점검도 함께 사라집니다.', 'Delete the "' + label + '" routine? Its scheduled checks are removed too.'));
 if (!confirmed) return;
 try {
  await api('/api/hubbot/routines/' + encodeURIComponent(routine.id), { method: 'DELETE' });
  hubBotRoutinesCache = hubBotRoutinesCache.filter(r => r.id !== routine.id);
  renderHubBotRoutines();
  renderHubBotNeedsYouBar();
  status('hubbotRoutineStatus', t('루틴을 삭제했습니다.', 'Routine deleted.'), 'success');
 } catch (error) {
  status('hubbotRoutineStatus', error && error.message ? error.message : t('루틴을 삭제하지 못했습니다.', 'Could not delete the routine.'), 'error');
 }
}
function renderHubBotRoutines() {
 const host = $('hubbotRoutineList');
 if (!host) return;
 host.replaceChildren();
 if (!hubBotRoutinesAvailable) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 루틴을 지원하지 않습니다. 연결된 허브를 업데이트하면 사용할 수 있습니다.', 'This hub does not support routines. Update the connected hub to use them.')));
  return;
 }
 if (!hubBotRoutinesCache.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-routine-empty-title', t('아직 루틴이 없습니다.', 'No routines yet.')));
  empty.append(el('p', 'hubbot-routine-empty-body', t('위 양식에 제목과 요청 내용을 적고 주기를 고르면, 허브봇이 정해진 시각에 스스로 확인하고 바뀐 점만 알려 줍니다.', 'Add a title, a request, and a cadence above and HubBot checks on its own and reports only what changed.')));
  const cta = el('button', 'primary');
  cta.type = 'button';
  cta.setAttribute('aria-label', t('첫 루틴 만들기 · 제목 입력칸으로 이동', 'Create the first routine · focus the title field'));
  cta.append(createKubaiIcon('plus', { size: 'sm' }), el('span', 'kub-lbl', t('첫 루틴 만들기', 'Create the first routine')));
  cta.addEventListener('click', focusHubBotRoutineTitle);
  empty.append(cta);
  host.append(empty);
  return;
 }
 for (const routine of hubBotRoutinesCache) {
  const statusKey = hubBotRoutineStatusKey(routine);
  const item = el('div', 'hubbot-ops-item' + (routine.enabled ? '' : ' is-inactive'));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', routine.title || clipText(routine.prompt, 40) || routine.id));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge st-' + statusKey, hubBotRoutineStatusLabel(statusKey)));
  badges.append(el('span', 'hubbot-ops-badge', hubBotRoutineNotifyLabel(routine.notify_policy)));
  if (routine.allow_bot_outreach) badges.append(el('span', 'hubbot-ops-badge is-muted', t('봇 확인 요청', 'Bot check-in')));
  head.append(badges);
  item.append(head);
  if (routine.prompt) item.append(el('p', 'hubbot-ops-rule', routine.prompt));
  const meta = el('div', 'hubbot-routine-meta');
  meta.append(el('span', 'hubbot-routine-schedule', hubBotRoutineScheduleText(routine)));
  meta.append(el('span', 'hubbot-routine-next', hubBotRoutineNextRunText(routine)));
  if (routine.quiet_hours_start && routine.quiet_hours_end) {
   meta.append(el('span', 'hubbot-routine-quiet', t('조용한 시간 ' + routine.quiet_hours_start + '–' + routine.quiet_hours_end, 'Quiet hours ' + routine.quiet_hours_start + '–' + routine.quiet_hours_end)));
  }
  item.append(meta);
  const lastRun = hubBotRoutineLastRunText(routine);
  if (lastRun) item.append(el('p', 'hubbot-routine-last', lastRun));
  const latestReceipt = Array.isArray(routine.recent_runs) && routine.recent_runs.length ? normalizeUsageReceipt(routine.recent_runs[0]) : null;
  const receiptText = latestReceipt ? formatUsageReceiptBadge(latestReceipt, lang !== 'en') : '';
  if (receiptText) item.append(el('p', 'hubbot-usage-receipt', receiptText));
  const acts = el('div', 'hubbot-ops-acts');
  const runBtn = el('button', 'primary');
  runBtn.type = 'button';
  runBtn.disabled = statusKey === 'running';
  runBtn.setAttribute('aria-label', t((routine.title || '루틴') + ' 지금 실행', 'Run ' + (routine.title || 'routine') + ' now'));
  runBtn.append(createKubaiIcon('play', { size: 'sm' }), el('span', 'kub-lbl', t('지금 실행', 'Run now')));
  runBtn.addEventListener('click', () => { runBtn.disabled = true; runBtn.setAttribute('aria-busy', 'true'); void runHubBotRoutine(routine, runBtn); });
  acts.append(runBtn);
  const toggleBtn = el('button', routine.enabled ? '' : 'primary');
  toggleBtn.type = 'button';
  toggleBtn.setAttribute('aria-pressed', String(!routine.enabled));
  toggleBtn.setAttribute('aria-label', routine.enabled ? t((routine.title || '루틴') + ' 일시정지', 'Pause ' + (routine.title || 'routine')) : t((routine.title || '루틴') + ' 재개', 'Resume ' + (routine.title || 'routine')));
  toggleBtn.append(createKubaiIcon(routine.enabled ? 'pause' : 'play', { size: 'sm' }), el('span', 'kub-lbl', routine.enabled ? t('일시정지', 'Pause') : t('재개', 'Resume')));
  toggleBtn.addEventListener('click', () => { toggleBtn.disabled = true; toggleBtn.setAttribute('aria-busy', 'true'); void toggleHubBotRoutine(routine, toggleBtn); });
  acts.append(toggleBtn);
  const delBtn = el('button', 'danger');
  delBtn.type = 'button';
  delBtn.setAttribute('aria-label', t((routine.title || '루틴') + ' 삭제', 'Delete ' + (routine.title || 'routine')));
  delBtn.append(createKubaiIcon('trash', { size: 'sm' }), el('span', 'kub-lbl', t('삭제', 'Delete')));
  delBtn.addEventListener('click', () => { void deleteHubBotRoutine(routine); });
  acts.append(delBtn);
  item.append(acts);
  host.append(item);
 }
}
// --- HubBot routines (end) ---
/* HUBBOT_JOBS_START */
const HUBBOT_JOB_STATUSES = ['queued', 'running', 'completed', 'failed', 'cancelled'];
const HUBBOT_JOB_KINDS = ['background', 'subagent', 'detached_turn', 'routine'];
const HUBBOT_JOB_FILTERS = ['all', 'active', 'completed', 'failed_cancelled'];
let hubBotJobsCache = [];
let hubBotRuntimeCache = null;
let hubBotJobsAvailable = true;
let hubBotJobsLoading = false;
let hubBotJobFilter = 'all';
let hubBotJobErrors = {};
let hubBotJobSteerDrafts = {};
function usageReceiptNumber(value, integerOnly = true) {
 const n = typeof value === 'number' ? value : (typeof value === 'string' && value.trim() !== '' ? Number(value) : Number.NaN);
 if (!Number.isFinite(n) || n < 0) return null;
 if (integerOnly && !Number.isSafeInteger(n)) return null;
 return n;
}
function usageReceiptText(value) {
 const out = text(value).trim();
 return out || null;
}
function normalizeUsageReceipt(raw) {
 const src = hubBotPlainObject(raw);
 if (!src) return null;
 const nested = hubBotPlainObject(src.receipt);
 const keys = ['input_tokens', 'output_tokens', 'total_tokens', 'tool_calls', 'duration_ms', 'provider', 'model', 'cost_usd', 'cost_status'];
 const valueOf = key => {
  if (nested && Object.prototype.hasOwnProperty.call(nested, key)) return nested[key];
  return Object.prototype.hasOwnProperty.call(src, key) ? src[key] : undefined;
 };
 const present = keys.some(key => {
  const value = valueOf(key);
  return value !== undefined && value !== null && !(typeof value === 'string' && value.trim() === '');
 });
 if (!present) return null;
 const rawCost = valueOf('cost_usd');
 const cost = typeof rawCost === 'number' ? rawCost : (typeof rawCost === 'string' && rawCost.trim() !== '' ? Number(rawCost) : Number.NaN);
 const costStatus = text(valueOf('cost_status')).trim().toLowerCase();
 const validKnownCost = costStatus === 'known' && Number.isFinite(cost) && cost >= 0;
 return {
  input_tokens: usageReceiptNumber(valueOf('input_tokens')),
  output_tokens: usageReceiptNumber(valueOf('output_tokens')),
  total_tokens: usageReceiptNumber(valueOf('total_tokens')),
  tool_calls: usageReceiptNumber(valueOf('tool_calls')),
  duration_ms: usageReceiptNumber(valueOf('duration_ms')),
  provider: usageReceiptText(valueOf('provider')),
  model: usageReceiptText(valueOf('model')),
  cost_usd: validKnownCost ? cost : null,
  cost_status: validKnownCost ? 'known' : 'unknown',
 };
}
function formatUsageReceiptBadge(receipt, isKo) {
 const src = hubBotPlainObject(receipt);
 if (!src) return '';
 const ko = isKo === true;
 const parts = [];
 const inputTokens = usageReceiptNumber(src.input_tokens);
 const outputTokens = usageReceiptNumber(src.output_tokens);
 const totalTokens = usageReceiptNumber(src.total_tokens);
 if (inputTokens !== null && outputTokens !== null) parts.push((ko ? '토큰 ' : 'tokens ') + inputTokens + '/' + outputTokens);
 else if (totalTokens !== null) parts.push((ko ? '토큰 ' : 'tokens ') + totalTokens);
 else parts.push(ko ? '토큰 미제공' : 'Tokens unknown');
 const toolCalls = usageReceiptNumber(src.tool_calls);
 if (toolCalls !== null) parts.push((ko ? '도구 ' : 'tools ') + toolCalls);
 const durationMs = usageReceiptNumber(src.duration_ms);
 if (durationMs !== null) {
  parts.push(durationMs >= 1000 ? ((durationMs / 1000).toFixed(durationMs % 1000 === 0 ? 0 : 1) + 's') : (durationMs + 'ms'));
 }
 const model = usageReceiptText(src.model);
 if (model) parts.push(model);
 const rawCost = src.cost_usd;
 const cost = typeof rawCost === 'number' ? rawCost : (typeof rawCost === 'string' && rawCost.trim() !== '' ? Number(rawCost) : Number.NaN);
 const validKnownCost = text(src.cost_status).trim().toLowerCase() === 'known' && Number.isFinite(cost) && cost >= 0;
 parts.push(validKnownCost ? ('$' + cost.toFixed(4)) : (ko ? '비용 미제공' : 'Cost unknown'));
 return parts.join(' · ');
}
function parseHubBotSteeringNotes(raw) {
 if (Array.isArray(raw)) {
  return raw.map(entry => {
   if (typeof entry === 'string') return entry.trim();
   const obj = hubBotPlainObject(entry);
   return obj ? text(obj.message || obj.text || obj.note).trim() : '';
  }).filter(Boolean);
 }
 const str = text(raw).trim();
 if (!str) return [];
 try {
  const parsed = JSON.parse(str);
  return Array.isArray(parsed) ? parseHubBotSteeringNotes(parsed) : [];
 } catch {
  return [];
 }
}
function normalizeHubBotJobStatus(value) {
 const raw = text(value).trim().toLowerCase();
 if (raw === 'pending' || raw === 'waiting') return 'queued';
 if (raw === 'in_progress' || raw === 'active') return 'running';
 if (raw === 'done' || raw === 'succeeded' || raw === 'ok' || raw === 'success') return 'completed';
 if (raw === 'error' || raw === 'failure') return 'failed';
 if (raw === 'canceled') return 'cancelled';
 return HUBBOT_JOB_STATUSES.indexOf(raw) >= 0 ? raw : 'queued';
}
function normalizeHubBotJob(raw, fallbackId = '') {
 const src = hubBotPlainObject(raw) || {};
 const rawId = src.id != null ? src.id : (src.job_id != null ? src.job_id : fallbackId);
 const id = text(rawId).trim();
 const kindRaw = text(src.kind || src.job_kind).trim().toLowerCase();
 const kind = HUBBOT_JOB_KINDS.indexOf(kindRaw) >= 0 ? kindRaw : 'background';
 const statusVal = normalizeHubBotJobStatus(src.status || src.state);
 const notesRaw = Array.isArray(src.steering_notes) ? src.steering_notes : src.steering_notes_json;
 const notes = parseHubBotSteeringNotes(notesRaw);
 const notesJson = typeof src.steering_notes_json === 'string' && src.steering_notes_json.trim()
  ? src.steering_notes_json.trim()
  : JSON.stringify(notes);
 return {
  id,
  kind,
  status: statusVal,
  title: text(src.title || src.name).trim(),
  prompt: text(src.prompt || src.request || src.instruction).trim(),
  room_id: text(src.room_id || src.source_room_id).trim(),
  batch_id: text(src.batch_id).trim(),
  progress_detail: text(src.progress_detail || src.progress).trim(),
  result_summary: text(src.result_summary || src.summary || src.output).trim(),
  error: text(src.error || src.last_error).trim(),
  steering_notes_json: notesJson,
  steering_notes: notes,
  requested_by: text(src.requested_by).trim(),
  allow_safe_outreach: src.allow_safe_outreach === true,
  created_at: text(src.created_at || src.createdAt).trim(),
  started_at: text(src.started_at || src.startedAt).trim(),
  finished_at: text(src.finished_at || src.finishedAt).trim(),
  receipt: normalizeUsageReceipt(src),
 };
}
function hubBotJobList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.jobs) ? src.jobs : (Array.isArray(src.items) ? src.items : (Array.isArray(src.data) ? src.data : []))) : []);
 const jobs = [];
 for (let i = 0; i < list.length; i += 1) {
  const raw = hubBotPlainObject(list[i]);
  if (!raw) continue;
  const hasExplicitId = raw.id != null && text(raw.id).trim() !== '' || (raw.job_id != null && text(raw.job_id).trim() !== '');
  const job = normalizeHubBotJob(raw, '');
  if (!hasExplicitId && !job.title && !job.prompt) continue;
  if (!job.id) continue;
  jobs.push(job);
 }
 return jobs;
}
function hubBotJobFromResponse(res) {
 const src = hubBotPlainObject(res) || {};
 const nested = hubBotPlainObject(src.job);
 return nested ? normalizeHubBotJob(nested) : null;
}
function normalizeHubBotRuntime(runtimeRes, jobsRes = null) {
 const rSrc = hubBotPlainObject(runtimeRes);
 const jSrc = hubBotPlainObject(jobsRes);
 const rawRuntime = text((rSrc && rSrc.runtime) || (jSrc && jSrc.runtime)).trim().toLowerCase();
 const isRust = rawRuntime === 'rust' || rawRuntime === 'rust-rig';
 let rustHealthy = false;
 if (rSrc && typeof rSrc.rust_healthy === 'boolean') {
  rustHealthy = rSrc.rust_healthy;
 } else if (rawRuntime === 'rust-rig') {
  rustHealthy = true;
 }
 const rustHealth = rSrc ? hubBotPlainObject(rSrc.rust_health) : null;
 return {
  runtime: isRust ? 'rust' : (rawRuntime || 'bun'),
  raw_runtime: rawRuntime || 'bun',
  rust_healthy: isRust && rustHealthy,
  rust_url: rSrc ? text(rSrc.rust_url).trim() : '',
  rust_health: rustHealth,
  available: Boolean(rSrc || jSrc),
 };
}
function hubBotRuntimeBadgeInfo(rt) {
 const info = rt && typeof rt === 'object' ? rt : null;
 const raw = info ? text(info.runtime || info.raw_runtime).trim().toLowerCase() : '';
 const isRust = raw === 'rust' || raw === 'rust-rig';
 if (isRust && info.rust_healthy === true) {
  return { state: 'healthy', className: 'is-healthy', label: t('Rust 엔진 정상', 'Rust engine healthy') };
 }
 if (isRust) {
  return { state: 'fallback', className: 'is-fallback', label: t('Bun 폴백 대기', 'Bun fallback standby') };
 }
 return { state: 'bun', className: 'is-bun', label: t('Bun 기본 모드', 'Bun default mode') };
}
function isHubBotJobActive(job) {
 return Boolean(job && (job.status === 'queued' || job.status === 'running'));
}
function hubBotJobCounts(jobs) {
 const list = Array.isArray(jobs) ? jobs : [];
 let running = 0;
 let queued = 0;
 let completed = 0;
 let failed = 0;
 let cancelled = 0;
 for (const job of list) {
  if (!job) continue;
  if (job.status === 'running') running += 1;
  else if (job.status === 'queued') queued += 1;
  else if (job.status === 'completed') completed += 1;
  else if (job.status === 'failed') failed += 1;
  else if (job.status === 'cancelled') cancelled += 1;
 }
 return { running, queued, active: running + queued, completed, failed, cancelled, total: list.length };
}
function hubBotActiveJobCount() {
 const fromList = hubBotJobCounts(hubBotJobsCache).active;
 if (fromList > 0) return fromList;
 if (hubBotRuntimeCache && hubBotRuntimeCache.rust_health) {
  return hubBotCount(hubBotRuntimeCache.rust_health.active_jobs);
 }
 return 0;
}
function hubBotJobCountersText(counts) {
 const c = counts || hubBotJobCounts([]);
 return t(
  '실행 중 ' + c.running + ' · 대기 ' + c.queued + ' · 전체 ' + c.total,
  'Running ' + c.running + ' · Queued ' + c.queued + ' · Total ' + c.total
 );
}
function hubBotJobStatusLabel(statusKey) {
 const key = normalizeHubBotJobStatus(statusKey);
 if (key === 'running') return t('실행 중', 'Running');
 if (key === 'completed') return t('완료', 'Completed');
 if (key === 'failed') return t('실패', 'Failed');
 if (key === 'cancelled') return t('취소됨', 'Cancelled');
 return t('대기 중', 'Queued');
}
function hubBotJobKindLabel(kind) {
 const key = text(kind).trim().toLowerCase();
 if (key === 'subagent') return t('서브에이전트', 'Subagent');
 if (key === 'detached_turn') return t('분리 실행', 'Detached turn');
 if (key === 'routine') return t('루틴', 'Routine');
 return t('백그라운드', 'Background');
}
function filterHubBotJobs(jobs, filter = hubBotJobFilter) {
 const list = Array.isArray(jobs) ? jobs : [];
 const mode = HUBBOT_JOB_FILTERS.indexOf(filter) >= 0 ? filter : 'all';
 if (mode === 'active') return list.filter(isHubBotJobActive);
 if (mode === 'completed') return list.filter(job => job && job.status === 'completed');
 if (mode === 'failed_cancelled') return list.filter(job => job && (job.status === 'failed' || job.status === 'cancelled'));
 return list;
}
function hubBotJobDateTimeText(value) {
 const ms = Date.parse(text(value).trim());
 if (!Number.isFinite(ms)) return '';
 const at = new Date(ms);
 const pad = n => String(n).padStart(2, '0');
 return (at.getMonth() + 1) + '/' + at.getDate() + ' ' + pad(at.getHours()) + ':' + pad(at.getMinutes());
}
function hubBotJobDurationText(job, nowMs = Date.now()) {
 const j = job || {};
 const startMs = Date.parse(text(j.started_at || j.created_at).trim());
 if (!Number.isFinite(startMs)) return '';
 const endMs = j.finished_at ? Date.parse(text(j.finished_at).trim()) : (isHubBotJobActive(j) ? nowMs : NaN);
 if (!Number.isFinite(endMs) || endMs < startMs) return '';
 const totalSec = Math.max(0, Math.floor((endMs - startMs) / 1000));
 const hours = Math.floor(totalSec / 3600);
 const mins = Math.floor((totalSec % 3600) / 60);
 const secs = totalSec % 60;
 if (hours > 0) return hours + 'h ' + String(mins).padStart(2, '0') + 'm';
 if (mins > 0) return mins + 'm ' + String(secs).padStart(2, '0') + 's';
 return secs + 's';
}
function hubBotJobTimeLine(job, nowMs = Date.now()) {
 const j = job || {};
 const stamp = hubBotJobDateTimeText(j.started_at || j.created_at);
 const dur = hubBotJobDurationText(j, nowMs);
 if (stamp && dur) return stamp + ' · ' + dur;
 return stamp || dur || '';
}
function hubBotJobErrorMessage(error, fallbackKo, fallbackEn) {
 const code = typeof hubBotApiStatus === 'function' ? hubBotApiStatus(error) : (error && Number.isFinite(Number(error.status)) ? Number(error.status) : 0);
 const errCode = error && typeof error === 'object' ? text(error.code).trim() : '';
 const errMsg = error && typeof error === 'object' ? text(error.message).trim() : '';
 if (code === 503 || errCode === 'rust_runtime_unavailable' || /rust_runtime_unavailable/i.test(errMsg)) {
  return t('Rust 백그라운드 엔진을 사용할 수 없습니다 (503). 잠시 후 다시 시도하거나 런타임 상태를 확인해 주세요.', 'Rust background engine is unavailable (503). Try again shortly or check runtime status.');
 }
 if (typeof isHubBotEndpointMissing === 'function' && isHubBotEndpointMissing(error)) {
  return t('이 허브는 백그라운드 작업 API를 지원하지 않습니다.', 'This hub does not support the background jobs API.');
 }
 return errMsg || t(fallbackKo, fallbackEn);
}
function setHubBotJobFilter(nextFilter) {
 hubBotJobFilter = HUBBOT_JOB_FILTERS.indexOf(nextFilter) >= 0 ? nextFilter : 'all';
 renderHubBotJobs();
}
function mergeHubBotJobIntoCache(updated) {
 if (!updated || !updated.id) return;
 const idx = hubBotJobsCache.findIndex(j => j.id === updated.id);
 if (idx >= 0) hubBotJobsCache[idx] = { ...hubBotJobsCache[idx], ...updated };
 else hubBotJobsCache = [updated].concat(hubBotJobsCache);
}
async function loadHubBotJobs(force = false) {
 if (typeof hubBotSnapshot === 'function' && !hubBotSnapshot()) return;
 if (hubBotJobsLoading) return;
 if (!force && hubBotRuntimeCache && hubBotJobsCache.length) { renderHubBotJobs(); return; }
 hubBotJobsLoading = true;
 const refreshBtn = typeof $ === 'function' ? $('hubbotJobsRefreshBtn') : null;
 if (refreshBtn) { refreshBtn.disabled = true; refreshBtn.setAttribute('aria-busy', 'true'); }
 try {
  const results = await Promise.all([
   hubBotOptionalGet('/api/hubbot/runtime').catch(error => {
    if (typeof isHubBotEndpointMissing === 'function' && isHubBotEndpointMissing(error)) return null;
    return null;
   }),
   hubBotOptionalGet('/api/hubbot/jobs?limit=50'),
  ]);
  const runtimeRes = results[0];
  const jobsRes = results[1];
  if (runtimeRes == null && jobsRes == null) {
   hubBotJobsAvailable = false;
   hubBotRuntimeCache = normalizeHubBotRuntime(null, null);
   hubBotJobsCache = [];
  } else {
   hubBotJobsAvailable = true;
   hubBotRuntimeCache = normalizeHubBotRuntime(runtimeRes, jobsRes);
   if (jobsRes != null) hubBotJobsCache = hubBotJobList(jobsRes);
  }
  if (typeof status === 'function') status('hubbotJobsStatus', '', 'success');
 } catch (error) {
  if (typeof isHubBotEndpointMissing === 'function' && isHubBotEndpointMissing(error)) {
   hubBotJobsAvailable = false;
   hubBotJobsCache = [];
  } else if (typeof status === 'function') {
   status('hubbotJobsStatus', hubBotJobErrorMessage(error, '백그라운드 작업 목록을 불러오지 못했습니다.', 'Could not load background jobs.'), 'error');
  }
 } finally {
  hubBotJobsLoading = false;
  if (refreshBtn) { refreshBtn.disabled = false; refreshBtn.removeAttribute('aria-busy'); }
 }
 renderHubBotJobs();
 if (typeof renderHubBotNeedsYouBar === 'function') renderHubBotNeedsYouBar();
}
async function steerHubBotJob(job, messageText, controls = {}) {
 if (!job || !job.id) return false;
 const trimmed = text(messageText).trim();
 const errNode = controls.errorNode || null;
 const inputNode = controls.inputNode || null;
 const btnNode = controls.buttonNode || null;
 if (!trimmed) {
  const msg = t('전달할 중간 지시 내용을 입력해 주세요.', 'Enter a steering instruction to send.');
  hubBotJobErrors[job.id] = msg;
  if (errNode) { errNode.textContent = msg; errNode.hidden = false; }
  if (inputNode) {
   inputNode.setAttribute('aria-invalid', 'true');
   if (typeof inputNode.focus === 'function') inputNode.focus();
  }
  return false;
 }
 delete hubBotJobErrors[job.id];
 if (errNode) { errNode.textContent = ''; errNode.hidden = true; }
 if (inputNode) inputNode.removeAttribute('aria-invalid');
 if (btnNode) { btnNode.disabled = true; btnNode.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/jobs/' + encodeURIComponent(job.id) + '/message', {
   method: 'POST',
   body: JSON.stringify({ message: trimmed }),
  });
  delete hubBotJobSteerDrafts[job.id];
  const updated = hubBotJobFromResponse(res);
  if (updated) {
   mergeHubBotJobIntoCache(updated);
  } else {
   const nextNotes = (Array.isArray(job.steering_notes) ? job.steering_notes : []).concat([trimmed]);
   mergeHubBotJobIntoCache({ ...job, steering_notes: nextNotes, steering_notes_json: JSON.stringify(nextNotes) });
  }
  if (inputNode) inputNode.value = '';
  renderHubBotJobs();
  if (typeof status === 'function') status('hubbotJobsStatus', t('중간 지시를 전달했습니다.', 'Steering instruction sent.'), 'success');
  return true;
 } catch (error) {
  const msg = hubBotJobErrorMessage(error, '중간 지시를 보내지 못했습니다.', 'Could not send the steering instruction.');
  hubBotJobErrors[job.id] = msg;
  if (errNode) { errNode.textContent = msg; errNode.hidden = false; }
  if (inputNode) inputNode.setAttribute('aria-invalid', 'true');
  if (btnNode) { btnNode.disabled = false; btnNode.removeAttribute('aria-busy'); }
  return false;
 }
}
async function cancelHubBotJob(job, controls = {}) {
 if (!job || !job.id) return false;
 const label = job.title || ('#' + job.id);
 const confirmed = window.confirm(t(
  '"' + label + '" 백그라운드 작업을 취소할까요? 진행 중인 작업은 중단되며 되돌릴 수 없습니다.',
  'Cancel background job "' + label + '"? In-progress work will stop and cannot be undone.'
 ));
 if (!confirmed) return false;
 const errNode = controls.errorNode || null;
 const btnNode = controls.buttonNode || null;
 delete hubBotJobErrors[job.id];
 if (errNode) { errNode.textContent = ''; errNode.hidden = true; }
 if (btnNode) { btnNode.disabled = true; btnNode.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/jobs/' + encodeURIComponent(job.id) + '/cancel', {
   method: 'POST',
   body: JSON.stringify({}),
  });
  delete hubBotJobSteerDrafts[job.id];
  const updated = hubBotJobFromResponse(res);
  if (updated) mergeHubBotJobIntoCache(updated);
  else mergeHubBotJobIntoCache({ ...job, status: 'cancelled' });
  renderHubBotJobs();
  if (typeof renderHubBotNeedsYouBar === 'function') renderHubBotNeedsYouBar();
  if (typeof status === 'function') status('hubbotJobsStatus', t('백그라운드 작업을 취소했습니다.', 'Background job cancelled.'), 'success');
  return true;
 } catch (error) {
  const msg = hubBotJobErrorMessage(error, '작업을 취소하지 못했습니다.', 'Could not cancel the job.');
  hubBotJobErrors[job.id] = msg;
  if (errNode) { errNode.textContent = msg; errNode.hidden = false; }
  if (btnNode) { btnNode.disabled = false; btnNode.removeAttribute('aria-busy'); }
  return false;
 }
}
function renderHubBotJobs() {
 const counts = hubBotJobCounts(hubBotJobsCache);
 const tabCount = typeof $ === 'function' ? $('hubbotTabJobsCount') : null;
 if (tabCount) {
  const activeCount = hubBotActiveJobCount();
  tabCount.textContent = String(activeCount);
  tabCount.hidden = activeCount === 0;
 }
 const pill = typeof $ === 'function' ? $('hubbotJobsRuntimePill') : null;
 if (pill) {
  const badgeInfo = hubBotRuntimeBadgeInfo(hubBotRuntimeCache);
  pill.className = 'hubbot-job-runtime-pill ' + badgeInfo.className;
  pill.textContent = badgeInfo.label;
 }
 const countersEl = typeof $ === 'function' ? $('hubbotJobsCounters') : null;
 if (countersEl) countersEl.textContent = hubBotJobCountersText(counts);
 const filterHost = typeof $ === 'function' ? $('hubbotJobsFilters') : null;
 if (filterHost && typeof filterHost.querySelectorAll === 'function') {
  for (const btn of filterHost.querySelectorAll('button[data-job-filter]')) {
   btn.setAttribute('aria-pressed', String(btn.dataset.jobFilter === hubBotJobFilter));
  }
 }
 const host = typeof $ === 'function' ? $('hubbotJobList') : null;
 if (!host) return;
 host.replaceChildren();
 const buildRefreshCta = (ariaKo, ariaEn) => {
  const cta = el('button', 'primary');
  cta.type = 'button';
  cta.setAttribute('aria-label', t(ariaKo, ariaEn));
  cta.append(createKubaiIcon('refresh', { size: 'sm' }), el('span', 'kub-lbl', t('새로고침', 'Refresh')));
  cta.addEventListener('click', () => { void loadHubBotJobs(true); });
  return cta;
 };
 if (!hubBotJobsAvailable) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('백그라운드 작업을 지원하지 않는 허브입니다.', 'Background jobs are not supported on this hub.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('연결된 허브를 최신 버전으로 업데이트하면 백그라운드 작업 목록과 중간 지시 기능을 사용할 수 있습니다.', 'Update the connected hub to view background jobs and send mid-flight steering instructions.')));
  empty.append(buildRefreshCta('백그라운드 작업 다시 확인', 'Retry loading background jobs'));
  host.append(empty);
  return;
 }
 const runtimeMode = hubBotRuntimeCache ? hubBotRuntimeCache.runtime : 'bun';
 if (runtimeMode !== 'rust' && !hubBotJobsCache.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('현재 Bun 기본 모드로 실행 중입니다.', 'Running in Bun default mode.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('Rust 사이드카 런타임(HUBBOT_RUNTIME=rust)이 활성화되지 않아 백그라운드 작업 풀이 대기 상태입니다.', 'The background job pool is inactive until the Rust sidecar runtime (HUBBOT_RUNTIME=rust) is enabled.')));
  empty.append(buildRefreshCta('런타임 및 작업 상태 새로고침', 'Refresh runtime and job status'));
  host.append(empty);
  return;
 }
 if (!hubBotJobsCache.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('진행 중인 백그라운드 작업이 없어요.', 'No background jobs yet.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('허브봇 채팅에서 긴 작업을 맡기면 여기에 실시간으로 표시됩니다.', 'Assign a long-running task in HubBot chat and it will appear here in real time.')));
  empty.append(buildRefreshCta('백그라운드 작업 새로고침', 'Refresh background jobs'));
  host.append(empty);
  return;
 }
 const visibleJobs = filterHubBotJobs(hubBotJobsCache, hubBotJobFilter);
 if (!visibleJobs.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('선택한 상태의 작업이 없습니다.', 'No jobs match this filter.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('전체 필터로 돌아가면 모든 백그라운드 작업을 확인할 수 있습니다.', 'Switch back to All to inspect every recorded background job.')));
  const resetBtn = el('button', 'primary');
  resetBtn.type = 'button';
  resetBtn.setAttribute('aria-label', t('전체 작업 보기', 'Show all jobs'));
  resetBtn.textContent = t('전체 보기', 'Show all');
  resetBtn.addEventListener('click', () => setHubBotJobFilter('all'));
  empty.append(resetBtn);
  host.append(empty);
  return;
 }
 for (const job of visibleJobs) {
  const active = isHubBotJobActive(job);
  const item = el('div', 'hubbot-ops-item' + (active ? '' : ' is-inactive'));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', job.title || clipText(job.prompt, 48) || ('#' + job.id)));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge st-' + job.status, hubBotJobStatusLabel(job.status)));
  badges.append(el('span', 'hubbot-ops-badge is-muted', hubBotJobKindLabel(job.kind)));
  if (job.batch_id) badges.append(el('span', 'hubbot-ops-badge hubbot-job-batch', t('배치 ' + job.batch_id, 'Batch ' + job.batch_id)));
  head.append(badges);
  item.append(head);
  const meta = el('div', 'hubbot-job-meta');
  meta.append(el('span', '', '#' + job.id));
  const timeText = hubBotJobTimeLine(job);
  if (timeText) meta.append(el('span', 'hubbot-job-time', timeText));
  if (job.room_id) meta.append(el('span', '', job.room_id));
  item.append(meta);
  const receiptText = job.receipt ? formatUsageReceiptBadge(job.receipt, lang !== 'en') : '';
  if (receiptText) item.append(el('p', 'hubbot-usage-receipt', receiptText));
  if (job.status === 'running' && job.progress_detail) {
   item.append(el('p', 'hubbot-job-detail', job.progress_detail));
  } else if (job.status === 'completed' && job.result_summary) {
   item.append(el('p', 'hubbot-job-detail', job.result_summary));
  } else if (job.prompt) {
   item.append(el('p', 'hubbot-ops-rule', clipText(job.prompt, 180)));
  }
  if (job.error) item.append(el('p', 'hubbot-job-error', job.error));
  if (Array.isArray(job.steering_notes) && job.steering_notes.length) {
   const latestNote = job.steering_notes[job.steering_notes.length - 1];
   item.append(el('p', 'hubbot-job-notes', t(
    '중간 지시 ' + job.steering_notes.length + '건 · 최근: ' + clipText(latestNote, 100),
    job.steering_notes.length + ' steering note(s) · Latest: ' + clipText(latestNote, 100)
   )));
  }
  if (active) {
   const safeKey = String(job.id).replace(/[^A-Za-z0-9_-]/g, '_');
   const inputId = 'hubbotJobSteer_' + safeKey;
   const errId = 'hubbotJobErr_' + safeKey;
   const existingErr = text(hubBotJobErrors[job.id]).trim();
   const steerRow = el('div', 'hubbot-job-steer');
   const steerLabel = document.createElement('label');
   steerLabel.className = 'sr-only';
   steerLabel.htmlFor = inputId;
   steerLabel.textContent = t((job.title || '#' + job.id) + ' 중간 지시 입력', 'Steering instruction for ' + (job.title || '#' + job.id));
   const steerInput = document.createElement('input');
   steerInput.type = 'text';
   steerInput.id = inputId;
   steerInput.className = 'hubbot-job-steer-input';
   steerInput.autocomplete = 'off';
   steerInput.maxLength = 500;
   steerInput.value = text(hubBotJobSteerDrafts[job.id]);
   steerInput.placeholder = t('진행 중인 작업에 중간 지시 입력…', 'Send a mid-flight steering note…');
   steerInput.setAttribute('aria-label', t((job.title || '#' + job.id) + ' 중간 지시', 'Steer ' + (job.title || '#' + job.id)));
   steerInput.setAttribute('aria-describedby', errId);
   if (existingErr) steerInput.setAttribute('aria-invalid', 'true');
   const steerBtn = el('button', 'primary');
   steerBtn.type = 'button';
   steerBtn.setAttribute('aria-label', t((job.title || '#' + job.id) + ' 중간 지시 전송', 'Send steer to ' + (job.title || '#' + job.id)));
   steerBtn.append(createKubaiIcon('reply', { size: 'sm' }), el('span', 'kub-lbl', t('지시 전송', 'Send steer')));
   const cancelBtn = el('button', 'danger');
   cancelBtn.type = 'button';
   cancelBtn.setAttribute('aria-label', t((job.title || '#' + job.id) + ' 작업 취소', 'Cancel job ' + (job.title || '#' + job.id)));
   cancelBtn.append(createKubaiIcon('stop', { size: 'sm' }), el('span', 'kub-lbl', t('취소', 'Cancel')));
   const errNode = el('p', 'hubbot-job-inline-err', existingErr);
   errNode.id = errId;
   errNode.setAttribute('role', 'alert');
   errNode.setAttribute('aria-live', 'polite');
   errNode.hidden = !existingErr;
   steerInput.addEventListener('input', () => {
    hubBotJobSteerDrafts[job.id] = steerInput.value;
    if (hubBotJobErrors[job.id]) {
     delete hubBotJobErrors[job.id];
     errNode.textContent = '';
     errNode.hidden = true;
     steerInput.removeAttribute('aria-invalid');
    }
   });
   steerInput.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    void steerHubBotJob(job, steerInput.value, { inputNode: steerInput, buttonNode: steerBtn, errorNode: errNode });
   });
   steerBtn.addEventListener('click', () => {
    void steerHubBotJob(job, steerInput.value, { inputNode: steerInput, buttonNode: steerBtn, errorNode: errNode });
   });
   cancelBtn.addEventListener('click', () => {
    void cancelHubBotJob(job, { buttonNode: cancelBtn, errorNode: errNode });
   });
   steerRow.append(steerLabel, steerInput, steerBtn, cancelBtn);
   item.append(steerRow, errNode);
  }
  host.append(item);
 }
}
/* HUBBOT_JOBS_END */
function renderHubBotApiProviderOptions() {
 const sel = $('hubbotApiProvider');
 if (!sel) return;
 const previous = text(sel.value).trim() || text((hubBotConfigCache || {}).provider).trim();
 const providers = hubBotProviderCatalog(hubBotConfigCache);
 sel.replaceChildren();
 for (const provider of providers) {
  const option = document.createElement('option');
  option.value = provider.id;
  option.textContent = provider.label || provider.id;
  sel.appendChild(option);
 }
 if (previous && !Array.from(sel.options).some(option => option.value === previous)) {
  const option = document.createElement('option');
  option.value = previous;
  option.textContent = previous;
  sel.appendChild(option);
 }
 if (previous && Array.from(sel.options).some(option => option.value === previous)) sel.value = previous;
}
function applyHubBotProviderDefaults() {
 const sel = $('hubbotApiProvider');
 if (!sel) return;
 const def = hubBotProviderDefaultsFor(hubBotConfigCache, sel.value);
 if (!def) return;
 const base = $('hubbotApiBaseUrl'), model = $('hubbotApiModel');
 if (base) base.value = def.baseUrl;
 if (model) model.value = def.model;
}
function applyHubBotProviderPreset(providerId) {
 const def = hubBotProviderDefaultsFor(hubBotConfigCache, providerId);
 if (!def) return;
 if ($('hubbotOauthBaseUrl')) $('hubbotOauthBaseUrl').value = def.baseUrl;
 if ($('hubbotOauthModel')) $('hubbotOauthModel').value = def.model;
 if ($('hubbotOauthToken')) $('hubbotOauthToken').value = '';
 const tokenInput = $('hubbotOauthToken');
 if (tokenInput && typeof tokenInput.focus === 'function') tokenInput.focus();
 setHubBotSettingsStatus(t('ocx 게이트웨이 기본값을 채웠습니다. 실행 중인 ocx Base URL과 토큰을 확인하세요.', 'Filled the ocx gateway defaults. Check the running ocx base URL and token.'), 'success');
}

if ($('ktmHubBotSettingsBtn')) $('ktmHubBotSettingsBtn').addEventListener('click', () => {
 void openHubBotSettingsDialog($('ktmHubBotSettingsBtn'));
});
if ($('onboardingHubBotBtn')) $('onboardingHubBotBtn').addEventListener('click', () => openHubBotRoom());
if ($('hubbotSettingsCloseX')) $('hubbotSettingsCloseX').addEventListener('click', closeHubBotSettingsDialog);
if ($('hubbotCloseBtn')) $('hubbotCloseBtn').addEventListener('click', closeHubBotSettingsDialog);
if ($('hubbotSettingsDialog')) {
 $('hubbotSettingsDialog').addEventListener('click', event => { if (event.target === $('hubbotSettingsDialog')) closeHubBotSettingsDialog(); });
 $('hubbotSettingsDialog').addEventListener('cancel', () => { stopHubBotAuthPolling(); });
 $('hubbotSettingsDialog').addEventListener('close', () => {
  stopHubBotAuthPolling();
  hubBotAuthFlow = null;
  setHubBotAuthStatus('', 'success');
  const focusTarget = hubBotSettingsReturnFocus;
  hubBotSettingsReturnFocus = null;
  if (focusTarget && typeof focusTarget.focus === 'function' && document.contains(focusTarget)) focusTarget.focus();
 });
}
for (const id of HUBBOT_TAB_IDS) {
 const tab = $(id);
 if (!tab) continue;
 tab.addEventListener('click', () => activateHubBotTab(id, false));
 tab.addEventListener('keydown', event => {
  if (!['ArrowRight', 'ArrowLeft', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault();
  const idx = HUBBOT_TAB_IDS.indexOf(id);
  const next = hubBotNextTabIndex(idx, event.key, HUBBOT_TAB_IDS.length);
  activateHubBotTab(HUBBOT_TAB_IDS[next], true);
 });
}
if ($('hubbotSettingsForm')) $('hubbotSettingsForm').addEventListener('submit', event => { event.preventDefault(); void saveHubBotConfig(); });
if ($('hubbotDetectTimezoneBtn')) $('hubbotDetectTimezoneBtn').addEventListener('click', () => {
 const input = $('hubbotUserTimezone');
 if (!input) return;
 try {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) input.value = text(zone).trim();
 } catch {}
});
if ($('hubbotTestBtn')) $('hubbotTestBtn').addEventListener('click', () => { void testHubBotConnection(); });
if ($('hubbotDecisionMode')) $('hubbotDecisionMode').addEventListener('change', syncHubBotDecisionModeUi);
if ($('hubbotDecisionProvider')) $('hubbotDecisionProvider').addEventListener('change', applyHubBotDecisionProviderDefaults);
if ($('hubbotDecisionTestBtn')) $('hubbotDecisionTestBtn').addEventListener('click', () => { void testHubBotDecision(); });
if ($('hubbotDecisionThreshold')) $('hubbotDecisionThreshold').addEventListener('change', () => {
 const input = $('hubbotDecisionThreshold');
 if (input) input.value = hubBotDecisionThreshold(input.value).toFixed(2);
});
if ($('hubbotResetBtn')) $('hubbotResetBtn').addEventListener('click', () => { void resetHubBotConfig(); });
if ($('hubbotApiProvider')) $('hubbotApiProvider').addEventListener('change', applyHubBotProviderDefaults);
if ($('hubbotAuthSubmitCodeBtn')) $('hubbotAuthSubmitCodeBtn').addEventListener('click', () => { void submitHubBotAuthCode(); });
if ($('hubbotAuthCancelBtn')) $('hubbotAuthCancelBtn').addEventListener('click', () => { void cancelHubBotAuth(); });
if ($('hubbotAuthSignOutBtn')) $('hubbotAuthSignOutBtn').addEventListener('click', () => { void signOutHubBotAuth(); });
if ($('hubbotAuthCopyCodeBtn')) $('hubbotAuthCopyCodeBtn').addEventListener('click', async () => {
 const code = hubBotAuthFlow ? text(hubBotAuthFlow.user_code).trim() : '';
 if (!code) return;
 try { await navigator.clipboard.writeText(code); showToast(t('인증 코드를 복사했습니다.', 'Authorization code copied.'), 'success'); } catch {}
});
if ($('hubbotNeedsYouScanBtn')) $('hubbotNeedsYouScanBtn').addEventListener('click', () => { void scanHubBotWatchdog(); });
if ($('hubbotNeedsYouApprovalJumpBtn')) $('hubbotNeedsYouApprovalJumpBtn').addEventListener('click', () => {
 let item = null;
 const cachedItems = (hubBotBriefingCache && Array.isArray(hubBotBriefingCache.pending_approval_items)) ? hubBotBriefingCache.pending_approval_items : [];
 item = cachedItems.length ? cachedItems[0] : null;
 if (!item && displayed && Array.isArray(displayed.approvals)) {
  const fallback = displayed.approvals.find(a => a && a.status === 'pending') || null;
  if (fallback) {
   item = {
    room_id: text(fallback.room_id || fallback.source_room_id).trim(),
    source_room_id: text(fallback.source_room_id).trim(),
    peer_id: text(fallback.peer_id || fallback.requester_id).trim(),
    requester_id: text(fallback.requester_id).trim(),
   };
  }
 }
 if (!item) return;
 const peerId = text(item.peer_id).trim();
 const requesterId = text(item.requester_id).trim();
 const targetRoom = text(item.room_id).trim() || text(item.source_room_id).trim() || (peerId ? 'direct:' + peerId : (requesterId ? 'direct:' + requesterId : 'all'));
 openMessengerRoom(targetRoom);
});
if ($('hubbotNeedsYouMemBtn')) $('hubbotNeedsYouMemBtn').addEventListener('click', () => { void openHubBotSettingsDialog($('hubbotNeedsYouMemBtn'), 'hubbotTabMemories'); });
if ($('hubbotNeedsYouMissionBtn')) $('hubbotNeedsYouMissionBtn').addEventListener('click', () => { void openHubBotSettingsDialog($('hubbotNeedsYouMissionBtn'), 'hubbotTabMissions'); });
if ($('hubbotNeedsYouToggle')) $('hubbotNeedsYouToggle').addEventListener('click', () => {
 const bar = $('hubbotNeedsYouBar');
 if (!bar) return;
 bar.classList.toggle('is-collapsed');
 renderHubBotNeedsYouBar();
});
if ($('hubbotNeedsYouDismissBtn')) $('hubbotNeedsYouDismissBtn').addEventListener('click', () => {
 hubBotNeedsBarDismissed = true;
 try { sessionStorage.setItem(HUBBOT_NEEDS_BAR_SESSION_KEY, '1'); } catch {}
 closeHubBotStalledPopover(false);
 renderHubBotNeedsYouBar();
});
if ($('hubbotNeedsYouStalledBtn')) $('hubbotNeedsYouStalledBtn').addEventListener('click', () => {
 const btn = $('hubbotNeedsYouStalledBtn');
 const pop = $('hubbotStalledPopover');
 if (!btn || !pop) return;
 const willOpen = pop.hidden;
 if (!willOpen) {
  closeHubBotStalledPopover(false);
  return;
 }
 const briefing = normalizeHubBotBriefing(hubBotBriefingCache || {});
 const items = Array.isArray(briefing.stalled_task_items) ? briefing.stalled_task_items : [];
 if (!items.length) {
  closeHubBotStalledPopover(false);
  return;
 }
 renderHubBotStalledPopover(pop, items, hubBotStalledPopoverCallbacks());
 pop.hidden = false;
 btn.setAttribute('aria-expanded', 'true');
});
document.addEventListener('keydown', event => {
 if (event.key !== 'Escape' && event.key !== 'Esc') return;
 const cmdDlg = $('cmdPaletteDialog');
 if (cmdDlg && cmdDlg.open && event.target && typeof cmdDlg.contains === 'function' && cmdDlg.contains(event.target)) return;
 const pop = $('hubbotStalledPopover');
 if (!pop || pop.hidden) return;
 event.preventDefault();
 event.stopPropagation();
 closeHubBotStalledPopover(true);
}, true);
if ($('hubbotMemAddBtn')) $('hubbotMemAddBtn').addEventListener('click', () => { void addHubBotMemory(); });
if ($('hubbotSeedDefaultGuidelinesBtn')) $('hubbotSeedDefaultGuidelinesBtn').addEventListener('click', () => { void seedHubBotDefaultGuidelines(); });
if ($('hubbotRunDreamBtn')) $('hubbotRunDreamBtn').addEventListener('click', () => { void runHubBotDream(false); });
if ($('hubbotDryRunDreamBtn')) $('hubbotDryRunDreamBtn').addEventListener('click', () => { void runHubBotDream(true); });
if ($('hubbotMemTitle')) $('hubbotMemTitle').addEventListener('keydown', event => {
 if (event.key !== 'Enter') return;
 event.preventDefault();
 void addHubBotMemory();
});
if ($('hubbotMissionPlanBtn')) $('hubbotMissionPlanBtn').addEventListener('click', () => { void planHubBotMission(); });
if ($('hubbotMissionGoal')) $('hubbotMissionGoal').addEventListener('keydown', event => {
 if (event.key !== 'Enter') return;
 event.preventDefault();
 void planHubBotMission();
});
if ($('hubbotRoutineKind')) $('hubbotRoutineKind').addEventListener('change', syncHubBotRoutineKindUi);
if ($('hubbotRoutineCreateBtn')) $('hubbotRoutineCreateBtn').addEventListener('click', () => { void createHubBotRoutine(); });
if ($('hubbotRoutineTitle')) $('hubbotRoutineTitle').addEventListener('keydown', event => {
 if (event.key !== 'Enter') return;
 event.preventDefault();
 void createHubBotRoutine();
});
if ($('hubbotNeedsYouRoutineBtn')) $('hubbotNeedsYouRoutineBtn').addEventListener('click', () => { if (typeof cqtOpenHubBotTab === 'function') cqtOpenHubBotTab('hubbotTabRoutines'); });
if ($('hubbotNeedsYouJobsBtn')) $('hubbotNeedsYouJobsBtn').addEventListener('click', () => { if (typeof cqtOpenHubBotTab === 'function') cqtOpenHubBotTab('hubbotTabJobs'); });
if ($('hubbotJobsRefreshBtn')) $('hubbotJobsRefreshBtn').addEventListener('click', () => { void loadHubBotJobs(true); });
if ($('hubbotJobsFilters')) {
 for (const btn of $('hubbotJobsFilters').querySelectorAll('button[data-job-filter]')) {
  btn.addEventListener('click', () => setHubBotJobFilter(btn.dataset.jobFilter));
 }
}
syncHubBotRoutineKindUi();
if ($('hubbotStallMinutes')) $('hubbotStallMinutes').addEventListener('change', () => {
 const input = $('hubbotStallMinutes');
 if (input) input.value = String(hubBotClampStallMinutes(input.value));
});

// --- Chat quick tools popover (bell) + header online badge (start) ---
const CQT_POPOVER_ID = 'chatQuickToolsPopover';
const CQT_BELL_ID = 'chatQuickToolsBellBtn';
function cqtIconShapes(name) {
 const shapes = {
  bell: [['path', { d: 'M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9' }], ['path', { d: 'M10.3 21a1.94 1.94 0 0 0 3.4 0' }]],
  apps: [['rect', { x: '3.5', y: '3.5', width: '7', height: '7', rx: '1.6' }], ['rect', { x: '13.5', y: '3.5', width: '7', height: '7', rx: '1.6' }], ['rect', { x: '3.5', y: '13.5', width: '7', height: '7', rx: '1.6' }], ['rect', { x: '13.5', y: '13.5', width: '7', height: '7', rx: '1.6' }]],
  control: [['circle', { cx: '12', cy: '12', r: '3.2' }], ['path', { d: 'M12 3.4v2.2M12 18.4v2.2M4.6 7.9l1.9 1.1M17.5 15l1.9 1.1M4.6 16.1l1.9-1.1M17.5 9l1.9-1.1' }]],
  search: [['circle', { cx: '11', cy: '11', r: '6.5' }], ['path', { d: 'm20 20-4.2-4.2' }]],
  people: [['path', { d: 'M15.5 20.5v-1.8a3.7 3.7 0 0 0-3.7-3.7H6.7A3.7 3.7 0 0 0 3 18.7v1.8' }], ['circle', { cx: '9.2', cy: '7.6', r: '3.4' }], ['path', { d: 'M20.8 20.5v-1.8a3.7 3.7 0 0 0-2.8-3.6M15.6 4.4a3.7 3.7 0 0 1 0 7.1' }]],
  call: [['path', { d: 'M20.5 16.9v2.3a1.9 1.9 0 0 1-2.1 1.9 18.6 18.6 0 0 1-8.1-2.9 18.3 18.3 0 0 1-5.6-5.6A18.6 18.6 0 0 1 1.8 4.1 1.9 1.9 0 0 1 3.7 2h2.3a1.9 1.9 0 0 1 1.9 1.6c.1.9.3 1.7.6 2.5a1.9 1.9 0 0 1-.4 2L7 9.3a15 15 0 0 0 5.6 5.6l1.2-1.1a1.9 1.9 0 0 1 2-.4c.8.3 1.6.5 2.5.6a1.9 1.9 0 0 1 1.6 1.9z' }]],
  speaker: [['path', { d: 'M11 5 6.5 9H3v6h3.5L11 19V5z' }], ['path', { d: 'M15.5 8.5a5 5 0 0 1 0 7' }], ['path', { d: 'M18.8 5.2a10 10 0 0 1 0 13.6' }]],
  refresh: [['path', { d: 'M20.5 11.5a8.5 8.5 0 1 1-2.6-6' }], ['path', { d: 'M20.5 4v4.5H16' }]],
  more: [['circle', { cx: '6', cy: '12', r: '1.4' }], ['circle', { cx: '12', cy: '12', r: '1.4' }], ['circle', { cx: '18', cy: '12', r: '1.4' }]],
 };
 return shapes[name] || shapes.more;
}
function createCqtIcon(name, className) {
 const ns = 'http://www.w3.org/2000/svg';
 const svg = document.createElementNS(ns, 'svg');
 svg.setAttribute('class', className || 'cqt-tool-ico');
 svg.setAttribute('viewBox', '0 0 24 24');
 svg.setAttribute('fill', 'none');
 svg.setAttribute('stroke', 'currentColor');
 svg.setAttribute('stroke-width', '1.75');
 svg.setAttribute('stroke-linecap', 'round');
 svg.setAttribute('stroke-linejoin', 'round');
 svg.setAttribute('aria-hidden', 'true');
 svg.setAttribute('focusable', 'false');
 for (const shape of cqtIconShapes(name)) {
  const node = document.createElementNS(ns, shape[0]);
  for (const key of Object.keys(shape[1])) node.setAttribute(key, shape[1][key]);
  svg.appendChild(node);
 }
 return svg;
}
function cqtOpenHubBotTab(tabId) {
 if (typeof openHubBotSettingsDialog !== 'function') return;
 void openHubBotSettingsDialog($(CQT_BELL_ID), tabId);
}
function cqtClickIfPresent(id) {
 const node = $(id);
 if (!node || typeof node.click !== 'function') return false;
 node.click();
 return true;
}
function cqtOpenPeersPanel() {
 if (!($('panel-peers'))) return;
 if (typeof setInspectorCollapsed === 'function') setInspectorCollapsed(false);
 if (typeof setTab === 'function') setTab('peers');
 $('panel-peers').scrollTop = 0;
}
function cqtRefreshSnapshot() {
 if (typeof refresh !== 'function') return;
 void refresh();
}
function cqtOpenRoomMenu() {
 if (cqtClickIfPresent('ktmRoomMenuBtn')) return;
 cqtClickIfPresent('moreToolsBtn');
}
function chatQuickToolDefs() {
 return [
  { id: 'apps', ko: '앱·모듈', en: 'Apps', icon: 'apps', run: () => cqtOpenHubBotTab('hubbotTabOps') },
  { id: 'control', ko: '설정·제어', en: 'Controls', icon: 'control', run: () => cqtOpenHubBotTab('hubbotTabSub') },
  { id: 'search', ko: '검색', en: 'Search', icon: 'search', run: () => { if (typeof openKtmRoomSearch === 'function') openKtmRoomSearch(); } },
  { id: 'people', ko: '담당자', en: 'People', icon: 'people', run: () => cqtOpenPeersPanel() },
  { id: 'call', ko: '음성 통화', en: 'Voice call', icon: 'call', run: () => cqtClickIfPresent('ktmCallBtn') },
  { id: 'speaker', ko: '소리·스피커', en: 'Sound', icon: 'speaker', run: () => cqtClickIfPresent('ktmAutoReadBtn') },
  { id: 'refresh', ko: '새로고침', en: 'Refresh', icon: 'refresh', run: () => cqtRefreshSnapshot() },
  { id: 'more', ko: '더보기', en: 'More', icon: 'more', run: () => cqtOpenRoomMenu() },
 ];
}
function cqtNeedsCount() {
 try {
  if (typeof hubBotSnapshotNumber === 'function') return Math.max(0, Number(hubBotSnapshotNumber('needs_you_count')) || 0);
 } catch {}
 return 0;
}
function buildChatQuickToolsPopover(needsCount) {
 const count = Math.max(0, Number(needsCount) || 0);
 const body = el('div', 'cqt-body');
 const needs = el('div', 'cqt-needs');
 const needsTitle = el('div', 'cqt-needs-title');
 needsTitle.appendChild(createCqtIcon('bell', 'cqt-needs-ico'));
 needsTitle.appendChild(el('span', 'cqt-needs-title-lbl', count > 0 ? t('확인 필요 ' + count + '건', count + ' need you') : t('확인 필요 0건', 'Nothing needs you')));
 needs.appendChild(needsTitle);
 needs.appendChild(el('p', 'cqt-needs-sub', t('승인·멈춤 작업이 기다리고 있습니다.', 'Approvals and stalled tasks are waiting.')));
 const needsLinks = el('div', 'cqt-needs-links');
 const scanBtn = el('button', 'cqt-needs-link', t('지금 점검', 'Scan now'));
 scanBtn.type = 'button';
 scanBtn.addEventListener('click', () => { closeChatQuickToolsPopover(); void scanHubBotWatchdog(); });
 const rulesBtn = el('button', 'cqt-needs-link', t('규칙·미션', 'Rules · Missions'));
 rulesBtn.type = 'button';
 rulesBtn.addEventListener('click', () => { closeChatQuickToolsPopover(); cqtOpenHubBotTab('hubbotTabMemories'); });
 needsLinks.append(scanBtn, rulesBtn);
 needs.appendChild(needsLinks);
 body.appendChild(needs);
 body.appendChild(el('div', 'cqt-sec-title', t('빠른 도구', 'Quick tools')));
 const grid = el('div', 'cqt-grid');
 for (const def of chatQuickToolDefs()) {
  const tool = el('button', 'cqt-tool');
  tool.type = 'button';
  tool.dataset.cqtTool = def.id;
  tool.setAttribute('aria-label', t(def.ko, def.en));
  tool.appendChild(createCqtIcon(def.icon, 'cqt-tool-ico'));
  tool.appendChild(el('span', 'cqt-tool-lbl', t(def.ko, def.en)));
  tool.addEventListener('click', () => {
   closeChatQuickToolsPopover();
   if (typeof def.run === 'function') def.run();
  });
  grid.appendChild(tool);
 }
 body.appendChild(grid);
 const foot = el('button', 'cqt-foot');
 foot.type = 'button';
 foot.dataset.cqtAction = 'settings';
 foot.appendChild(el('span', 'cqt-foot-lbl', t('알림 및 도구 설정', 'Notification & tool settings')));
 foot.appendChild(el('span', 'cqt-foot-chev', '>'));
 foot.addEventListener('click', () => { closeChatQuickToolsPopover(); cqtOpenHubBotTab('hubbotTabSub'); });
 body.appendChild(foot);
 return body;
}
function positionChatQuickToolsPopover() {
 const pop = $(CQT_POPOVER_ID), bell = $(CQT_BELL_ID);
 const host = pop ? pop.parentElement : null;
 if (!pop || !bell || !host) return;
 if (typeof bell.getBoundingClientRect !== 'function' || typeof host.getBoundingClientRect !== 'function') return;
 const bellRect = bell.getBoundingClientRect();
 const hostRect = host.getBoundingClientRect();
 if (!bellRect || !hostRect) return;
 const top = Math.round(bellRect.bottom - hostRect.top + 6);
 pop.style.top = (top > 0 ? top : 52) + 'px';
 if (hostRect.width > 0 && hostRect.width <= 520) {
  pop.style.left = '';
  pop.style.right = '';
  return;
 }
 const width = pop.offsetWidth || 0;
 if (width > 0 && hostRect.width > 0) {
  const maxLeft = Math.max(8, hostRect.width - width - 8);
  const left = Math.round(Math.min(Math.max(8, bellRect.right - hostRect.left - width), maxLeft));
  pop.style.left = left + 'px';
  pop.style.right = 'auto';
 }
}
function cqtBellDotShouldShow() {
 if (cqtNeedsCount() > 0) return true;
 try {
  if (typeof firstUnreadRoomId === 'function' && firstUnreadRoomId()) return true;
 } catch {}
 return false;
}
function syncChatQuickToolsBellDot() {
 const dot = document.querySelector('#' + CQT_BELL_ID + ' .cqt-bell-dot');
 if (!dot) return;
 dot.hidden = !cqtBellDotShouldShow();
}
function openChatQuickToolsPopover() {
 const pop = $(CQT_POPOVER_ID), bell = $(CQT_BELL_ID);
 if (!pop) return;
 pop.replaceChildren(buildChatQuickToolsPopover(cqtNeedsCount()));
 pop.hidden = false;
 if (bell) bell.setAttribute('aria-expanded', 'true');
 positionChatQuickToolsPopover();
 syncChatQuickToolsBellDot();
 const firstLink = pop.querySelector('.cqt-needs-link');
 if (firstLink && typeof firstLink.focus === 'function') firstLink.focus({ preventScroll: true });
}
function closeChatQuickToolsPopover(restoreFocus = false) {
 const pop = $(CQT_POPOVER_ID), bell = $(CQT_BELL_ID);
 if (!pop || pop.hidden) return;
 pop.hidden = true;
 if (bell) {
  bell.setAttribute('aria-expanded', 'false');
  if (restoreFocus && typeof bell.focus === 'function') bell.focus({ preventScroll: true });
 }
}
function toggleChatQuickToolsPopover() {
 const pop = $(CQT_POPOVER_ID);
 if (!pop) return;
 if (pop.hidden) openChatQuickToolsPopover();
 else closeChatQuickToolsPopover(true);
}
function wireChatQuickToolsBell() {
 const badge = $('ktmHeadOnlineBadge');
 if (badge) {
  const onlineLabel = t('온라인', 'Online');
  badge.setAttribute('aria-label', onlineLabel);
  badge.title = onlineLabel;
 }
 const bell = $(CQT_BELL_ID);
 if (bell) {
  bell.setAttribute('aria-label', t('알림 및 빠른 도구', 'Notifications & quick tools'));
  bell.title = t('알림 및 빠른 도구', 'Notifications & quick tools');
  bell.addEventListener('click', event => {
   event.stopPropagation();
   toggleChatQuickToolsPopover();
  });
 }
 const pop = $(CQT_POPOVER_ID);
 if (pop) pop.addEventListener('click', event => event.stopPropagation());
 document.addEventListener('click', event => {
  const panel = $(CQT_POPOVER_ID);
  if (!panel || panel.hidden) return;
  const target = event.target;
  if (!target || typeof target.closest !== 'function') return;
  if (target.closest('#' + CQT_POPOVER_ID) || target.closest('#' + CQT_BELL_ID)) return;
  closeChatQuickToolsPopover();
 });
 document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' && event.key !== 'Esc') return;
  const panel = $(CQT_POPOVER_ID);
  if (!panel || panel.hidden) return;
  event.preventDefault();
  closeChatQuickToolsPopover(true);
 });
 window.addEventListener('resize', () => {
  const panel = $(CQT_POPOVER_ID);
  if (panel && !panel.hidden) positionChatQuickToolsPopover();
 });
 syncChatQuickToolsBellDot();
}
// --- Chat quick tools popover (bell) + header online badge (end) ---
wireChatQuickToolsBell();
wireChatVisualLightbox();

hydrateKubaiIconSlots(document);
getScheduleState();
setBoardMode(boardOpen, false);
if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(true, false);
applyStaticLang();
renderTopology(); bootstrap();
initPwaAndPush();
setTimeout(() => { void checkHubUpdates(false); void loadVoiceConfig(); void loadTelephonyConfig({ silent: true }); }, 1200);
if (/^#room=.+/.test(location.hash || '')) {
 workspaceAutoOpenLater(() => openUrlTargetFromPush(location.href), 600);
} else if (isStandalonePwa() && !boardOpen && !scheduleOpen && window.innerWidth <= 760) {
 // When launched as an installed mobile PWA on /dashboard, land directly in Messenger.
 workspaceAutoOpenLater(() => {
  if (!boardOpen && !scheduleOpen && $('messengerDialog') && !$('messengerDialog').open) {
   openMessengerRoom(firstUnreadRoomId() || activeRoomId);
  }
 }, 550);
}
