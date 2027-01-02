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
 opencode: { baseUrl: 'https://opencode.ai/zen/v1', model: 'deepseek-v4.1-flash-free' },
 ollama: { baseUrl: 'http://127.0.0.1:11434/v1', model: 'llama3.1' },
 'openai-compat': { baseUrl: '', model: '' },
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
 { id: 'opencode', label: 'OpenCode Zen (무료 모델)' },
 { id: 'ollama', label: 'Ollama (로컬)' },
 { id: 'openai-compat', label: 'Custom OpenAI 호환' },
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
  activity: text(raw.activity) === 'working' && !(typeof live !== 'undefined' && !live) ? 'working' : 'idle',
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
 return hb && hb.mode === 'autonomous' ? t('AI 자율', 'AI Auto') : t('LLM 미연결', 'LLM not connected');
}
function hubBotModeStatusLine(hb) {
 if (!hb) return '';
 if (hb.mode === 'autonomous') {
  const brain = [text(hb.provider), text(hb.model)].filter(Boolean).join('/');
  return t('AI 자율', 'AI Auto') + (brain ? ' · ' + brain : '');
 }
 return t('LLM 미연결 (무키)', 'LLM not connected (no key)');
}
function hubBotActivityLine(hb) {
 if (!hb) return '';
 if (hb.activity === 'working') return clipText(text(hb.activity_detail).trim(), 42) || t('작업 중…', 'Working…');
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
const HUBBOT_CONFIG_TOP_LEVEL_KEYS = Object.freeze(['subscription_clis', 'providers', 'active_auth_flow', 'subscriptions', 'cli_status', 'default_guidelines', 'default_system_prompt', 'decision_providers', 'decision_stats', 'reasoning_capabilities', 'reasoning_effort']);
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
 const saveIntent = text(v.saveIntent).trim().toLowerCase();
 const legacyOauth = Boolean(oauthToken || oauthBaseUrl || oauthRefreshUrl);
 const isOauth = saveIntent === 'oauth' || ((saveIntent !== 'api' && saveIntent !== 'preserve') && legacyOauth);
 const payload = {
  confirm_before_action: v.confirmBeforeAction !== false,
  auto_welcome: v.autoWelcome !== false,
  proactive_watchdog: v.proactiveWatchdog !== false,
  stall_threshold_minutes: hubBotClampStallMinutes(v.stallThresholdMinutes),
  system_prompt_extra: text(v.systemPromptExtra).trim(),
  user_timezone: text(v.userTimezone).trim(),
 };
 if (typeof v.worksAlone === 'boolean') payload.action_autonomy = v.worksAlone ? 'operator' : 'ask_each';
 if (typeof v.deploysAlone === 'boolean') payload.deploy_autonomy = v.deploysAlone ? 'verified' : 'ask';
 if (saveIntent === 'preserve') {
  // Preserve mode never touches provider/model/base/auth or OAuth fields.
  payload.reasoning_effort = hubBotNormalizeReasoningEffort(v.reasoningEffort, hubBotReasoningLevelsFor(ex, text(ex.provider).trim(), text(ex.model).trim()));
  return payload;
 }
 payload.provider = isOauth ? 'oauth-bearer' : provider;
 const oauthCanBorrowApi = saveIntent !== 'oauth';
 payload.base_url = isOauth ? (oauthBaseUrl || (oauthCanBorrowApi ? baseUrl : '')) : baseUrl;
 payload.model = isOauth ? (oauthModel || (oauthCanBorrowApi ? model : '')) : model;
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
 // Reasoning effort is normalized against the levels the hub reports for the
 // provider + model being saved; an unsupported pick snaps to the safe 'auto'.
 payload.reasoning_effort = hubBotNormalizeReasoningEffort(v.reasoningEffort, hubBotReasoningLevelsFor(ex, payload.provider, payload.model));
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
 return t('현재: LLM 미연결', 'Current: LLM not connected') + (brain ? ' · ' + brain : '');
}
// --- HubBot decision model helpers (3-stage off/shadow/on) ---
const HUBBOT_DECISION_MODES = Object.freeze(['off', 'shadow', 'on']);
const HUBBOT_DECISION_DEFAULT_THRESHOLD = 0.7;
const HUBBOT_DECISION_PROVIDER_FALLBACK = Object.freeze([
 { id: 'jev-typesafe', label: 'TypeSafe Jev (Direct · System One)', baseUrl: 'https://api.typesafe.ai/v1/systemone', model: 'jev-1.13.0', needsKey: true, descKo: '출력 토큰 0 · 네이티브 디시전', descEn: 'Zero output tokens · native decision' },
 { id: 'jev-openrouter', label: 'TypeSafe Jev (typesafe/jev-1.14)', baseUrl: 'https://openrouter.ai/api/alpha/decisions', model: 'typesafe/jev-1.14', needsKey: true, descKo: '출력 토큰 0 · 네이티브 디시전', descEn: 'Zero output tokens · native decision' },
 { id: 'google-decision', label: 'Google Gemini Decision 2', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/decisions', model: 'gemini-decision-2', needsKey: true, descKo: '출력 토큰 0 · 네이티브 디시전', descEn: 'Zero output tokens · native decision' },
 { id: 'google-flash-lite', label: 'Google Gemini Flash-Lite', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash-lite', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'openai-nano', label: 'OpenAI GPT-5 nano', baseUrl: 'https://api.openai.com/v1', model: 'gpt-5-nano', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'anthropic-haiku', label: 'Anthropic Claude Haiku', baseUrl: 'https://api.anthropic.com', model: 'claude-haiku-4-5', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'zai-flash', label: 'Z.AI GLM Flash', baseUrl: 'https://api.z.ai/api/coding/paas/v4', model: 'glm-5.3-flash', needsKey: true, descKo: '초경량 분류', descEn: 'Ultra-light classifier' },
 { id: 'opencode', label: 'OpenCode Zen (무료 모델)', baseUrl: 'https://opencode.ai/zen/v1', model: 'jev-1.13-free', needsKey: false, descKo: '무료 기본 디시전 · 키 없이 시작', descEn: 'Free default decision · start without a key' },
 { id: 'ocx-proxy', label: 'OpenCodex 게이트웨이 (ocx)', baseUrl: 'http://127.0.0.1:8080/v1', model: 'google/gemini-decision-2', needsKey: false, descKo: '출력 토큰 0 · 로컬 게이트웨이', descEn: 'Zero output tokens · local gateway' },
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
// API key status clarity: a saved key is replace-only, an unsaved key must ask
// for a new one. "Leave blank to keep" may only appear when a key is stored.
function hubBotKeySavedFlag(value) {
 return value === true || value === 'true';
}
function hubBotMainKeySaved(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 return hubBotKeySavedFlag(src.has_api_key) || Boolean(text(src.api_key_hint).trim());
}
function hubBotDecisionKeySaved(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 return hubBotKeySavedFlag(src.has_decision_api_key) || Boolean(text(src.decision_api_key_hint).trim());
}
function hubBotKeyStatusText(hasSavedKey, savedHint) {
 const hint = text(savedHint).trim();
 if (hasSavedKey === true || hint) {
  const shown = hint || '••••';
  return t('키 저장됨: ' + shown + ' (새 키 입력 시 교체)', 'Key saved: ' + shown + ' (enter a new key to replace)');
 }
 return t('키 미저장 · 새 API 키를 입력해 주세요.', 'Key not saved · enter an API key.');
}
function hubBotMainKeyStatusText(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 return hubBotKeyStatusText(hubBotMainKeySaved(src), src.api_key_hint);
}
function hubBotDecisionKeyStatusText(cfg, needsKey) {
 if (needsKey === false) return t('이 제공자는 API 키가 필요 없습니다.', 'This provider does not need an API key.');
 const src = hubBotPlainObject(cfg) || {};
 return hubBotKeyStatusText(hubBotDecisionKeySaved(src), src.decision_api_key_hint);
}
function hubBotKeyPlaceholder(hasSavedKey) {
 return hasSavedKey === true
  ? t('저장된 키를 유지하려면 비워두세요', 'Leave blank to keep the saved key')
  : t('새 API 키 입력', 'Enter a new API key');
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
 const provider = text(v.provider).trim() || 'none';
 const payload = {
  decision_mode: mode,
  decision_enabled: mode !== 'off',
  decision_provider: provider,
  decision_model: text(v.model).trim(),
  decision_confidence_threshold: hubBotDecisionThreshold(v.threshold),
 };
 if (typeof hubBotDecisionCredentialPayloadFields === 'function') {
  hubBotDecisionCredentialPayloadFields(payload, v, provider);
 } else {
  payload.decision_base_url = text(v.baseUrl).trim();
  const apiKey = text(v.apiKey).trim();
  if (apiKey) payload.decision_api_key = apiKey;
  if (v.clearApiKey === true) payload.clear_decision_api_key = true;
 }
 return payload;
}
// --- HubBot fallback LLM (main-model error auto switch) ---
// Compact provider row (buttons, no <select>) mirroring the mobile sheet.
let hubBotFallbackProvider = 'none';
let hubBotFallbackWired = false;
function hubBotFallbackProviderFor(id, cfg) {
 const src = cfg !== undefined ? cfg : (typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {});
 return hubBotFallbackProviderSpec(id, src);
}
function hubBotFallbackKeySaved(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 return hubBotKeySavedFlag(src.has_fallback_api_key) || Boolean(text(src.fallback_api_key_hint).trim());
}
function collectHubBotFallbackFormValues() {
 return {
  provider: hubBotFallbackProvider,
  model: $('hubbotFallbackModel') ? $('hubbotFallbackModel').value : '',
 };
}
// Vault-safe: credentials and base URLs live in the Providers tab, so model
// settings saves never echo fallback_base_url / fallback_api_key.
function buildHubBotFallbackPayload(values = {}) {
 const v = hubBotPlainObject(values) || {};
 const src = typeof hubBotConfigCache !== 'undefined' ? (hubBotPlainObject(hubBotConfigCache) || {}) : {};
 const provider = hubBotFallbackProviderFor(v.provider, src);
 const payload = {
  fallback_provider: provider.id,
  fallback_model: text(v.model).trim(),
 };
 const chain = Array.isArray(src.fallback_models) ? src.fallback_models : [];
 const storedProvider = text(src.fallback_provider || (chain[0] && chain[0].provider)).trim() || 'none';
 const switching = provider.id !== storedProvider;
 const storedMode = typeof hubBotSlotCredentialMode === 'function' ? hubBotSlotCredentialMode(src, 'fallback') : text(src.fallback_credential_mode).trim();
 if (switching && provider.id !== 'none') payload.fallback_credential_mode = 'inherit';
 else if (storedMode === 'inherit' || storedMode === 'own' || storedMode === 'none') payload.fallback_credential_mode = storedMode;
 return payload;
}
// Refreshes the pressed chips, badge and saved-credential note.
function syncHubBotFallbackChips() {
 const cfg = hubBotPlainObject(typeof hubBotConfigCache !== 'undefined' ? hubBotConfigCache : {}) || {};
 const spec = hubBotFallbackProviderFor(hubBotFallbackProvider, cfg);
 const group = $('hubbotFallbackProviderGroup');
 if (group) {
  for (const btn of group.querySelectorAll('button[data-fallback-provider]')) {
   btn.setAttribute('aria-pressed', btn.dataset.fallbackProvider === spec.id ? 'true' : 'false');
  }
 }
 const badge = $('hubbotFallbackProviderBadge');
 if (badge) badge.textContent = t(spec.labelKo, spec.labelEn);
 const hint = $('hubbotFallbackProviderHint');
 if (hint) {
  hint.textContent = hubBotFallbackProvider === 'none'
   ? t('제공자를 고르면 저장된 모델을 불러옵니다.', 'Choosing a provider loads the saved model.')
   : t('제공자 탭에 저장된 인증·주소를 자동 사용합니다.', 'Uses the credentials and endpoint saved in Providers.');
 }
 if (typeof hubBotSyncSlotCredentialModeUi === 'function') hubBotSyncSlotCredentialModeUi('fallback');
}
function renderHubBotFallbackSection() {
 const section = $('hubbotFallbackSection');
 if (!section) return;
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 hubBotFallbackProvider = hubBotFallbackProviderFor(cfg.fallback_provider, cfg).id;
 const group = $('hubbotFallbackProviderGroup');
 if (group) {
  if (!hubBotFallbackWired) {
   hubBotFallbackWired = true;
   group.addEventListener('click', event => {
    const target = event.target;
    const btn = target && typeof target.closest === 'function' ? target.closest('button[data-fallback-provider]') : null;
    if (!btn) return;
    const currentCfg = hubBotPlainObject(hubBotConfigCache) || {};
    hubBotFallbackProvider = btn.dataset.fallbackProvider;
    const def = hubBotFallbackSwitchValues(hubBotFallbackProvider, currentCfg);
    if ($('hubbotFallbackModel')) $('hubbotFallbackModel').value = text(def.model);
    if (typeof hubBotHydrateTierModelPicker === 'function') hubBotHydrateTierModelPicker({ select: 'hubbotFallbackModelSelect', input: 'hubbotFallbackModel', providerId: hubBotFallbackProvider === 'none' ? '' : hubBotFallbackProvider, slot: 'fallback', currentValue: text(def.model) });
    syncHubBotFallbackChips();
   });
  }
  group.replaceChildren();
  for (const entry of hubBotFallbackProviderChoices(cfg)) {
   const btn = document.createElement('button');
   btn.type = 'button';
   btn.dataset.fallbackProvider = entry.id;
   btn.setAttribute('aria-pressed', entry.id === hubBotFallbackProvider ? 'true' : 'false');
   btn.textContent = t(entry.labelKo, entry.labelEn);
   group.append(btn);
  }
 }
 if ($('hubbotFallbackModel')) $('hubbotFallbackModel').value = text(cfg.fallback_model);
 if (typeof hubBotHydrateTierModelPicker === 'function') hubBotHydrateTierModelPicker({ select: 'hubbotFallbackModelSelect', input: 'hubbotFallbackModel', providerId: hubBotFallbackProvider === 'none' ? '' : hubBotFallbackProvider, slot: 'fallback', currentValue: text(cfg.fallback_model) });
 syncHubBotFallbackChips();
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
   scheduled_at: text(obj.scheduled_at).trim(),
   next_schedule: hubBotPlainObject(obj.next_schedule) ? { scheduled_at: text(obj.next_schedule.scheduled_at).trim() } : null,
   due_at: text(obj.due_at).trim(),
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
HUBBOT_TAB_IDS.push('hubbotTabModels');
const HUBBOT_PANEL_IDS = ['hubbotPanelSub', 'hubbotPanelKey', 'hubbotPanelOps', 'hubbotPanelMemories', 'hubbotPanelMissions'];
HUBBOT_PANEL_IDS.push('hubbotPanelRoutines');
HUBBOT_PANEL_IDS.push('hubbotPanelJobs');
HUBBOT_PANEL_IDS.push('hubbotPanelModels');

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
 // This room's header; work for another room shows there.
 if (Array.isArray(hb.working_rooms) && !hb.working_rooms.includes(HUBBOT_ROOM_ID)) hb = { ...hb, activity: 'idle', activity_detail: '' };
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
 btn.setAttribute('aria-label', t('허브봇 설정', 'HubBot Settings'));
 btn.title = t('허브봇 설정 · 구독 인증 · API 키 설정', 'HubBot Settings · subscription & API key settings');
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
 if (typeof syncHubBotProviderDetailStatus === 'function') syncHubBotProviderDetailStatus();
}
function setHubBotAuthStatus(message, kind = 'error') {
 const node = $('hubbotAuthStatus');
 if (!node) return;
 const msg = text(message);
 node.textContent = msg;
 node.hidden = !msg.trim();
 node.classList.toggle('error', kind === 'error');
 node.classList.toggle('success', kind === 'success');
 if (typeof syncHubBotProviderDetailStatus === 'function') syncHubBotProviderDetailStatus();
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
function syncHubBotUi() {
 const hb = hubBotSnapshot();
 const host = $('hubbotEntryHost');
 if (host) host.hidden = !hb;
 const appBtn = $('hubbotAppBtn');
 if (appBtn) appBtn.hidden = !hb;
 const onboardBtn = $('onboardingHubBotBtn');
 if (onboardBtn) onboardBtn.hidden = !hb;
 const dlg = $('hubbotSettingsDialog');
 if (!hb && dlg && dlg.open) {
  stopHubBotAuthPolling();
  dlg.close();
 }
 if (hb && dlg && dlg.open) renderHubBotSubCards();
 if (hb) openHubBotConnectionsFromLink();
}
function activateHubBotTab(tabId, moveFocus = false) {
 const target = HUBBOT_TAB_IDS.includes(tabId) ? tabId : HUBBOT_TAB_IDS[0];
 // Every entry into an ops tab starts on its list view; the create/edit form
 // is one deliberate step deeper.
 if (typeof resetHubBotOpsSubViews === 'function') resetHubBotOpsSubViews();
 // #hubbotTabKey stays in the DOM for panel wiring but is hidden; panelKey
 // details keep the visible "제공자" tab selected so tabs never appear to jump.
 const visualTab = target === 'hubbotTabKey' ? 'hubbotTabSub' : target;
 const dlg = $('hubbotSettingsDialog'); if (dlg) dlg.scrollTop = 0;
 if (typeof hubBotHandleProviderTabSwitch === 'function') hubBotHandleProviderTabSwitch(target);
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
 if (moveFocus) {
  const tab = $(visualTab);
  if (tab && typeof tab.focus === 'function') tab.focus();
 }
 if (target === 'hubbotTabOps') void loadHubBotSkills();
 if (target === 'hubbotTabMemories') { void loadHubBotDreamHistory(); void loadHubBotEvolutions(); }
 if (target === 'hubbotTabRoutines') void loadHubBotRoutines();
 if (target === 'hubbotTabModels') {
  const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
  renderHubBotFallbackSection();
  if (typeof renderHubBotPrimaryModelCard === 'function') renderHubBotPrimaryModelCard(cfg);
  if (typeof renderHubBotFrontierSection === 'function') renderHubBotFrontierSection(cfg);
 }
 if (target === 'hubbotTabJobs') void loadHubBotJobs(true);
}
async function loadHubBotConfig(force = false) {
 if (hubBotConfigCache && !force) return hubBotConfigCache;
 const res = await api('/api/hubbot/config');
 hubBotConfigCache = hubBotConfigFromResponse(res);
 return hubBotConfigCache;
}
function syncHubBotDialog() {
 if (typeof hubBotOnProviderConfigSynced === 'function') hubBotOnProviderConfigSynced();
 const hb = hubBotSnapshot();
 const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
 const summary = $('hubbotSettingsSummary');
 if (summary) summary.textContent = hubBotSettingsSummaryText(cfg, hb);
 renderHubBotApiProviderOptions();
 renderHubBotDecisionSection();
 renderHubBotFallbackSection();
 renderHubBotOpenCodeCard();
 if (typeof renderHubBotPrimaryModelCard === 'function') renderHubBotPrimaryModelCard(cfg);
 if (typeof renderHubBotFrontierSection === 'function') renderHubBotFrontierSection(cfg);
 const providerSel = $('hubbotApiProvider');
 const provider = text(cfg.provider).trim();
 if (providerSel && provider && Array.from(providerSel.options).some(o => o.value === provider)) providerSel.value = provider;
 if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = text(cfg.base_url);
 if ($('hubbotApiModel')) $('hubbotApiModel').value = text(cfg.model);
 if ($('hubbotApiKey')) $('hubbotApiKey').value = '';
 if ($('hubbotApiKeyClear')) $('hubbotApiKeyClear').checked = false;
 if (typeof syncHubBotWebSearchUi === 'function') syncHubBotWebSearchUi(cfg);
 const oauthBound = cfg.auth_type === 'oauth_bearer' || cfg.auth_type === 'subscription' || text(cfg.provider) === 'oauth-bearer';
 if ($('hubbotOauthBaseUrl')) $('hubbotOauthBaseUrl').value = text(cfg.oauth_base_url || (oauthBound ? cfg.base_url : ''));
 if ($('hubbotOauthModel')) $('hubbotOauthModel').value = text(cfg.oauth_model || (oauthBound ? cfg.model : ''));
 if ($('hubbotOauthToken')) $('hubbotOauthToken').value = '';
 if ($('hubbotOauthRefreshUrl')) $('hubbotOauthRefreshUrl').value = text(cfg.oauth_refresh_url);
 if ($('hubbotOauthRefreshToken')) $('hubbotOauthRefreshToken').value = '';
 if ($('hubbotConfirmBeforeAction')) $('hubbotConfirmBeforeAction').checked = cfg.confirm_before_action !== false;
 if ($('hubbotActionAutonomy')) $('hubbotActionAutonomy').checked = cfg.action_autonomy === 'operator';
 if ($('hubbotDeployAutonomyRow')) {
  // An older hub does not know this setting.
  $('hubbotDeployAutonomyRow').hidden = typeof cfg.deploy_autonomy !== 'string';
  $('hubbotDeployAutonomy').checked = cfg.deploy_autonomy === 'verified';
 }
 syncHubBotAutonomyToggle();
 if ($('hubbotAutoWelcome')) $('hubbotAutoWelcome').checked = cfg.auto_welcome !== false;
 if ($('hubbotProactiveWatchdog')) $('hubbotProactiveWatchdog').checked = hubBotWatchdogEnabled(cfg);
 if ($('hubbotStallMinutes')) $('hubbotStallMinutes').value = String(hubBotClampStallMinutes(cfg.stall_threshold_minutes));
 if ($('hubbotSystemPromptExtra')) $('hubbotSystemPromptExtra').value = text(cfg.system_prompt_extra);
 if ($('hubbotUserTimezone')) $('hubbotUserTimezone').value = text(cfg.user_timezone);
 syncHubBotReasoningGroup();
 const keyHint = $('hubbotApiKeyHint');
 if (keyHint) keyHint.textContent = hubBotMainKeyStatusText(cfg);
 const keyInput = $('hubbotApiKey');
 if (keyInput) keyInput.placeholder = hubBotKeyPlaceholder(hubBotMainKeySaved(cfg));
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
 if (typeof renderHubBotProviderUi === 'function') renderHubBotProviderUi();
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
 if (typeof hubBotApplyProviderDetailVisibility === 'function') hubBotApplyProviderDetailVisibility();
}
async function openHubBotSettingsDialog(trigger = null, tabId = 'hubbotTabSub') {
 const dlg = $('hubbotSettingsDialog');
 if (!dlg) return;
 if (!hubBotSnapshot()) return;
 hubBotSettingsReturnFocus = trigger || document.activeElement;
 setHubBotSettingsStatus('', 'success');
 setHubBotAuthStatus('', 'success');
 if (typeof hubBotResetProviderDetail === 'function') hubBotResetProviderDetail({ restoreSnapshot: true });
 if (typeof resetHubBotOpsSubViews === 'function') resetHubBotOpsSubViews();
 activateHubBotTab(tabId, false);
 if (!dlg.open) dlg.showModal();
 dlg.scrollTop = 0;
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
 void loadHubBotAskRules();
 void loadHubBotReviewer();
 void loadHubBotConnections();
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
 if (typeof hubBotOnProviderDialogClosed === 'function') hubBotOnProviderDialogClosed();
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
 const dlg = $('hubbotSettingsDialog'); if (dlg) dlg.scrollTop = 0;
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
  worksAlone: $('hubbotActionAutonomy') ? Boolean($('hubbotActionAutonomy').checked) : undefined,
  deploysAlone: $('hubbotDeployAutonomyRow') && !$('hubbotDeployAutonomyRow').hidden ? Boolean($('hubbotDeployAutonomy').checked) : undefined,
  autoWelcome: Boolean($('hubbotAutoWelcome') && $('hubbotAutoWelcome').checked),
  proactiveWatchdog: $('hubbotProactiveWatchdog') ? Boolean($('hubbotProactiveWatchdog').checked) : true,
  stallThresholdMinutes: $('hubbotStallMinutes') ? $('hubbotStallMinutes').value : 15,
  systemPromptExtra: $('hubbotSystemPromptExtra') ? $('hubbotSystemPromptExtra').value : '',
  userTimezone: $('hubbotUserTimezone') ? $('hubbotUserTimezone').value : '',
  reasoningEffort: hubBotReasoningEffort,
  saveIntent: typeof hubBotProviderSaveIntent === 'function' ? hubBotProviderSaveIntent() : undefined,
 };
}
// A custom OpenAI-compatible endpoint is only usable once both the address and
// the model name are filled in; the same guard covers save and connection test.
function hubBotCustomCompatIncomplete() {
 const sel = $('hubbotApiProvider');
 if (!sel || text(sel.value).trim() !== 'openai-compat') return false;
 const intent = typeof hubBotProviderSaveIntent === 'function' ? hubBotProviderSaveIntent() : 'api';
 if (intent === 'preserve') return false;
 return !text($('hubbotApiBaseUrl') && $('hubbotApiBaseUrl').value).trim() || !text($('hubbotApiModel') && $('hubbotApiModel').value).trim();
}
async function saveHubBotConfig() {
 const btn = $('hubbotSaveBtn');
 if (hubBotCustomCompatIncomplete()) {
  setHubBotSettingsStatus(t('Custom OpenAI 호환은 Base URL과 모델을 모두 입력해야 저장됩니다.', 'A custom OpenAI-compatible provider needs both a base URL and a model.'), 'error');
  return;
 }
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 setHubBotSettingsStatus(t('저장 중…', 'Saving…'), 'success');
 try {
  const modelsMode = Boolean($('hubbotSettingsDialog') && $('hubbotSettingsDialog').dataset.footerMode === 'models');
  const payload = modelsMode ? buildHubBotModelsPrimaryPayload(hubBotConfigCache || {}) : buildHubBotConfigPayload(collectHubBotConfigFormValues(), hubBotConfigCache || {});
  if (!modelsMode) Object.assign(payload, buildHubBotDecisionPayload(collectHubBotDecisionFormValues()), buildHubBotFallbackPayload(collectHubBotFallbackFormValues()));
  if (!modelsMode) Object.assign(payload, typeof buildHubBotWebSearchPayload === 'function' ? buildHubBotWebSearchPayload() : {}, typeof buildHubBotFrontierPayload === 'function' ? buildHubBotFrontierPayload(hubBotConfigCache || {}) : {});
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
 if (hubBotCustomCompatIncomplete()) {
  setHubBotSettingsStatus(t('Custom OpenAI 호환은 Base URL과 모델을 먼저 입력해 주세요.', 'Enter the base URL and model for the custom OpenAI-compatible provider first.'), 'error');
  return;
 }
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
  keyInput.placeholder = needsKey ? hubBotKeyPlaceholder(hubBotDecisionKeySaved(hubBotConfigCache)) : '';
 }
 const badge = $('hubbotDecisionProviderBadge');
 if (badge) badge.textContent = hubBotDecisionProviderDescription(hubBotConfigCache, provider);
 const hint = $('hubbotDecisionApiKeyHint');
 if (hint) hint.textContent = hubBotDecisionKeyStatusText(hubBotConfigCache, needsKey);
 if (isHubBotLocalDecisionProvider(provider)) void loadHubBotDecisionLocalStatus(provider, false);
 if (typeof hubBotSyncDecisionCredentialUi === 'function') hubBotSyncDecisionCredentialUi(provider, hubBotConfigCache);
 if (typeof hubBotHydrateTierModelPicker === 'function') {
  const modelVal = $('hubbotDecisionModel') ? $('hubbotDecisionModel').value : def.model;
  const lookup = typeof hubBotDecisionModelProvider === 'function' ? hubBotDecisionModelProvider(provider) : provider;
  hubBotHydrateTierModelPicker({ select: 'hubbotDecisionModelSelect', input: 'hubbotDecisionModel', providerId: lookup === 'none' ? '' : lookup, slot: 'decision', currentValue: modelVal });
 }
 syncHubBotDecisionModeUi();
}
// --- HubBot reasoning effort (provider + model aware) ---
// The hub's authoritative `reasoning_capabilities` block (`levels`,
// `supported`, `by_provider`) wins whenever present; the maps below are the
// clean client-side fallback used only when an older hub omits the block.
const HUBBOT_REASONING_KNOWN = Object.freeze(new Set(['auto', 'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']));
const HUBBOT_REASONING_DEFAULT_LEVELS = Object.freeze(['auto', 'off', 'low', 'medium', 'high']);
const HUBBOT_REASONING_LABELS = Object.freeze({
 auto: ['자동', 'Auto'],
 off: ['끄기', 'Off'],
 minimal: ['최소', 'Minimal'],
 low: ['낮음', 'Low'],
 medium: ['보통', 'Medium'],
 high: ['높음', 'High'],
 xhigh: ['최고', 'Highest'],
 max: ['최대', 'Max'],
});
const HUBBOT_REASONING_FALLBACK_BY_MODEL = Object.freeze({
 'gpt-5': ['auto', 'off', 'minimal', 'low', 'medium', 'high', 'xhigh'],
 o1: ['auto', 'off', 'low', 'medium', 'high'],
 o3: ['auto', 'off', 'low', 'medium', 'high'],
 o4: ['auto', 'off', 'low', 'medium', 'high'],
 'glm-5': ['auto', 'off', 'low', 'medium', 'high'],
 'claude-opus-4': ['auto', 'off', 'low', 'high'],
 'claude-sonnet-4': ['auto', 'off', 'low', 'medium', 'high'],
 'gemini-3': ['auto', 'off', 'low', 'medium', 'high'],
 'gemini-2.5': ['auto', 'off', 'low', 'medium', 'high'],
 'deepseek-v4': ['auto', 'off', 'low', 'medium', 'high'],
 'jev-1.14': ['auto', 'off', 'low', 'medium', 'high'],
});
let hubBotReasoningEffort = 'auto';
let hubBotReasoningRendered = '';
let hubBotReasoningWired = false;
function hubBotReasoningLabel(level) {
 const labels = HUBBOT_REASONING_LABELS[text(level).trim().toLowerCase()];
 return labels ? t(labels[0], labels[1]) : text(level).trim();
}
function hubBotNormalizeReasoningEffort(value, levels) {
 const v = text(value).trim().toLowerCase();
 const allowed = Array.isArray(levels) && levels.length ? levels : HUBBOT_REASONING_DEFAULT_LEVELS;
 return allowed.indexOf(v) >= 0 ? v : 'auto';
}
// Unified Fast/Frontier resolver lives in 73-hubbot-web-search.js so this
// module stays under the 2,500-line cap. It intersects per-model/provider
// levels against the full canonical set and never narrows to the active
// model's top-level caps.levels.
function hubBotReasoningLevelsFor(cfg, provider, model) {
 const levels = typeof hubBotResolveReasoningLevels === 'function'
  ? hubBotResolveReasoningLevels(cfg, provider, model)
  : ['auto', 'off', 'low', 'medium', 'high'];
 return levels;
}
function hubBotWireReasoningListeners() {
 if (hubBotReasoningWired) return;
 hubBotReasoningWired = true;
 const bind = node => {
  if (!node || node._hubBotReasoningBound) return;
  node._hubBotReasoningBound = true;
  node.addEventListener('input', () => renderHubBotReasoningGroup());
  node.addEventListener('change', () => renderHubBotReasoningGroup());
 };
 bind($('hubbotApiProvider'));
 bind($('hubbotApiModel'));
 bind($('hubbotPrimaryModelProvider'));
 bind($('hubbotPrimaryModelInput'));
 bind($('hubbotPrimaryModelSelect'));
}
// Rebuilds the segmented pills when the supported set changes; otherwise just
// refreshes the pressed state, badge, and the 1-line unsupported note.
function renderHubBotReasoningGroup() {
 hubBotWireReasoningListeners();
 const group = $('hubbotReasoningEffortGroup');
 if (!group) return;
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 const dlg = $('hubbotSettingsDialog');
 const modelsTab = Boolean(
  (dlg && dlg.dataset && dlg.dataset.footerMode === 'models')
  || ($('hubbotTabModels') && $('hubbotTabModels').getAttribute('aria-selected') === 'true')
 );
 const providerSel = $('hubbotApiProvider');
 const modelInput = $('hubbotApiModel');
 const cfgProvider = text(cfg.provider).trim() || 'none';
 let provider = '';
 let model = '';
 if (modelsTab) {
  const primarySel = $('hubbotPrimaryModelProvider');
  const primaryInput = $('hubbotPrimaryModelInput');
  const primaryModelSel = $('hubbotPrimaryModelSelect');
  provider = text(primarySel && primarySel.value).trim();
  model = text(primaryInput && primaryInput.value).trim();
  if (!model) {
   const picked = text(primaryModelSel && primaryModelSel.value).trim();
   if (picked && picked !== '__custom__') model = picked;
  }
  if (!model && provider === cfgProvider) model = text(cfg.model).trim();
 }
 if (!provider) provider = text(providerSel && providerSel.value).trim() || text(cfg.provider).trim();
 if (!model) model = text(modelInput && modelInput.value).trim() || text(cfg.model).trim();
 const levels = hubBotReasoningLevelsFor(cfg, provider, model);
 const sig = levels.join(',');
 if (sig !== hubBotReasoningRendered) {
  hubBotReasoningRendered = sig;
  group.replaceChildren();
  for (const level of levels) {
   const btn = document.createElement('button');
   btn.type = 'button';
   btn.dataset.effort = level;
   btn.setAttribute('aria-pressed', level === hubBotReasoningEffort ? 'true' : 'false');
   btn.textContent = hubBotReasoningLabel(level);
   btn.addEventListener('click', () => {
    hubBotReasoningEffort = level;
    renderHubBotReasoningGroup();
   });
   group.append(btn);
  }
 } else {
  for (const btn of group.querySelectorAll('button[data-effort]')) {
   btn.setAttribute('aria-pressed', btn.dataset.effort === hubBotReasoningEffort ? 'true' : 'false');
  }
 }
 const state = $('hubbotReasoningState');
 if (state) state.textContent = hubBotReasoningLabel(hubBotReasoningEffort);
 const note = $('hubbotReasoningNote');
 if (note) {
  const supported = levels.indexOf(hubBotReasoningEffort) >= 0;
  note.hidden = supported;
  if (!supported) {
   note.textContent = t(
    '이 모델은 "' + hubBotReasoningLabel(hubBotReasoningEffort) + '" 수준을 지원하지 않습니다. 저장하면 자동으로 조정됩니다.',
    'This model does not support the "' + hubBotReasoningLabel(hubBotReasoningEffort) + '" level. Saving snaps it to Auto.'
   );
  }
 }
}
function syncHubBotReasoningGroup() {
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 hubBotReasoningEffort = hubBotNormalizeReasoningEffort(text(cfg.reasoning_effort).trim(), null);
 renderHubBotReasoningGroup();
}
// Working alone only means something while HubBot asks before acting.
function syncHubBotAutonomyToggle() {
 const asks = $('hubbotConfirmBeforeAction');
 const alone = $('hubbotActionAutonomy');
 if (!asks || !alone) return;
 alone.disabled = !asks.checked;
 asks.onchange = syncHubBotAutonomyToggle;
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
 if (hint) hint.textContent = hubBotDecisionKeyStatusText(cfg, needsKey);
 const decisionKeyInput = $('hubbotDecisionApiKey');
 if (decisionKeyInput) decisionKeyInput.placeholder = needsKey ? hubBotKeyPlaceholder(hubBotDecisionKeySaved(cfg)) : '';
 if (typeof hubBotSyncDecisionCredentialUi === 'function') hubBotSyncDecisionCredentialUi(provider, cfg);
 if (typeof hubBotHydrateTierModelPicker === 'function') {
  const modelVal = $('hubbotDecisionModel') ? $('hubbotDecisionModel').value : text(cfg.decision_model).trim() || def.model;
  const lookup = typeof hubBotDecisionModelProvider === 'function' ? hubBotDecisionModelProvider(provider) : provider;
  hubBotHydrateTierModelPicker({ select: 'hubbotDecisionModelSelect', input: 'hubbotDecisionModel', providerId: lookup === 'none' ? '' : lookup, slot: 'decision', currentValue: modelVal });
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
 if (!window.confirm(t('허브봇 설정을 지우고 LLM 미연결 상태로 돌아갈까요?', 'Clear HubBot settings and return to LLM not connected?'))) return;
 const btn = $('hubbotResetBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  await api('/api/hubbot/config', { method: 'DELETE' });
  hubBotConfigCache = null;
  hubBotAuthFlow = null;
  stopHubBotAuthPolling();
  renderHubBotAuthCard();
  syncHubBotDialog();
  setHubBotSettingsStatus(t('LLM 미연결로 초기화했습니다.', 'Reset to LLM not connected.'), 'success');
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
function hubBotStalledScheduleSource(item) {
 // Unified task+schedule SSOT: a stalled item carries its schedule directly
 // (scheduled_at / next_schedule.scheduled_at / due_at) or via the matching
 // task row in state.tasks, resolved by id.
 const obj = hubBotPlainObject(item) || {};
 const next = hubBotPlainObject(obj.next_schedule) || {};
 const direct = text(obj.scheduled_at).trim() || text(next.scheduled_at).trim() || text(obj.due_at).trim();
 if (direct) return direct;
 const idVal = obj.id != null ? String(obj.id).trim() : '';
 if (!idVal) return '';
 const taskList = typeof state !== 'undefined' && state && Array.isArray(state.tasks) ? state.tasks : [];
 for (const task of taskList) {
  if (!task || typeof task !== 'object') continue;
  if (String(task.id == null ? '' : task.id).trim() !== idVal) continue;
  const taskNext = hubBotPlainObject(task.next_schedule) || {};
  const fromTask = text(task.scheduled_at).trim() || text(taskNext.scheduled_at).trim() || text(task.due_at).trim();
  if (fromTask) return fromTask;
 }
 return '';
}
function hubBotStalledScheduleInfo(value, nowMs) {
 // Compact human label for the stalled-row time pill: 오늘/내일 HH:MM within
 // the next two days, MM/DD HH:MM otherwise; past times are flagged overdue.
 const raw = text(value).trim();
 if (!raw) return null;
 const ms = Date.parse(raw);
 if (!Number.isFinite(ms)) return { label: raw, overdue: false };
 const now = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
 const date = new Date(ms);
 const pad = n => String(n).padStart(2, '0');
 const hm = pad(date.getHours()) + ':' + pad(date.getMinutes());
 const nowDate = new Date(now);
 const startDay = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
 const nowDay = Date.UTC(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate());
 const dayDelta = Math.round((startDay - nowDay) / 86400000);
 const _t = typeof t === 'function' ? t : (ko) => ko;
 let label;
 if (dayDelta === 0) label = _t('오늘 ', 'Today ') + hm;
 else if (dayDelta === 1) label = _t('내일 ', 'Tomorrow ') + hm;
 else label = pad(date.getMonth() + 1) + '/' + pad(date.getDate()) + ' ' + hm;
 return { label, overdue: ms < now };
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
  const scheduleInfo = hubBotStalledScheduleInfo(hubBotStalledScheduleSource(item));
  if (scheduleInfo && scheduleInfo.label) {
   const timePill = doc.createElement('span');
   timePill.className = 'hubbot-stalled-time' + (scheduleInfo.overdue ? ' is-overdue' : '');
   timePill.textContent = scheduleInfo.label;
   timePill.title = (scheduleInfo.overdue ? _t('기한 지남', 'Overdue') : _t('예정 시각', 'Scheduled time')) + ' · ' + scheduleInfo.label;
   titleLine.appendChild(timePill);
  }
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
 const editingId = typeof hubBotMemoryEditingId === 'string' ? hubBotMemoryEditingId : '';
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
  if (editingId) {
   // Editing omits `active` on purpose so a paused rule stays paused, and the
   // scope keeps whatever value the card carried even outside the 3 presets.
   await api('/api/hubbot/memories/' + encodeURIComponent(editingId), { method: 'PATCH', body: JSON.stringify({ title: title || rule.slice(0, 40), rule, scope }) });
  } else {
   await api('/api/hubbot/memories', { method: 'POST', body: JSON.stringify({ title: title || rule.slice(0, 40), rule, scope, active: true }) });
  }
  if (typeof closeHubBotMemForm === 'function') closeHubBotMemForm();
  if (titleEl) titleEl.value = '';
  if (ruleEl) ruleEl.value = '';
  if (scopeEl) scopeEl.value = 'global';
  hubBotMemoriesCache = [];
  await loadHubBotMemories(true);
  // The form is closed at this point, so the save confirmation must live in
  // the now-visible list view; the form status element stays for validation.
  status('hubbotMemListStatus', editingId ? t('공유 규칙을 수정했습니다.', 'Shared rule updated.') : t('공유 규칙을 추가했습니다.', 'Shared rule added.'), 'success');
  status('hubbotMemStatus', '', 'success');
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
  status('hubbotMemListStatus', next ? t('규칙을 켰습니다.', 'Rule enabled.') : t('규칙을 껐습니다.', 'Rule disabled.'), 'success');
  renderHubBotNeedsYouBar();
 } catch (error) {
  status('hubbotMemListStatus', error && error.message ? error.message : t('규칙을 바꾸지 못했습니다.', 'Could not update the rule.'), 'error');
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
  status('hubbotMemListStatus', t('규칙을 삭제했습니다.', 'Rule deleted.'), 'success');
 } catch (error) {
  status('hubbotMemListStatus', error && error.message ? error.message : t('규칙을 삭제하지 못했습니다.', 'Could not delete the rule.'), 'error');
 }
}
// --- OpenCode Zen free defaults & signup link (start) ---
const HUBBOT_OPENCODE_ID = 'opencode';
const HUBBOT_OPENCODE_AUTH_URL = 'https://opencode.ai/auth';
function hubBotOpenCodeLlmDefaults() {
 const def = hubBotProviderDefaultsFor(hubBotConfigCache, HUBBOT_OPENCODE_ID);
 return {
  baseUrl: text(def && def.baseUrl).trim() || 'https://opencode.ai/zen/v1',
  model: text(def && def.model).trim() || 'deepseek-v4.1-flash-free',
 };
}
function hubBotOpenCodeDecisionDefaults() {
 const def = hubBotDecisionProviderDefaultsFor(hubBotConfigCache, HUBBOT_OPENCODE_ID);
 return {
  baseUrl: text(def.baseUrl).trim() || 'https://opencode.ai/zen/v1',
  model: text(def.model).trim() || 'jev-1.13-free',
 };
}
// "Unconfigured" means the hub still runs the keyless Stage 1 brain (no LLM
// provider saved) or the fast decision model is off / not picked yet.
function hubBotLlmUnconfigured() {
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 return !text(cfg.provider).trim() && !text(cfg.base_url).trim() && !text(cfg.model).trim();
}
function hubBotDecisionUnconfigured() {
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 const provider = text(cfg.decision_provider).trim();
 return hubBotDecisionModeFromConfig(cfg) === 'off' || !provider || provider === 'none';
}
function hubBotSelectedOpenCodeLlm() {
 const sel = $('hubbotApiProvider');
 return Boolean(sel) && text(sel.value).trim() === HUBBOT_OPENCODE_ID;
}
function hubBotSelectedOpenCodeDecision() {
 const sel = $('hubbotDecisionProvider');
 return Boolean(sel) && text(sel.value).trim() === HUBBOT_OPENCODE_ID;
}
function hubBotOpenCodeCardVisible() {
 return hubBotSelectedOpenCodeLlm() || hubBotSelectedOpenCodeDecision() || hubBotLlmUnconfigured() || hubBotDecisionUnconfigured();
}
function hubBotSelectOptionExists(sel, value) {
 return Boolean(sel) && Array.from(sel.options).some(option => option.value === value);
}
// Selects `opencode` on a provider dropdown, appending the option when an
// older hub catalog does not advertise it, so the defaults pass fills the fields.
function hubBotChooseOpenCode(sel, label) {
 if (!sel) return;
 if (!hubBotSelectOptionExists(sel, HUBBOT_OPENCODE_ID)) {
  const option = document.createElement('option');
  option.value = HUBBOT_OPENCODE_ID;
  option.textContent = label;
  sel.appendChild(option);
 }
 sel.value = HUBBOT_OPENCODE_ID;
}
function applyHubBotOpenCodeDefaults() {
 if (typeof markHubBotApiDirty === 'function') markHubBotApiDirty();
 const llm = hubBotOpenCodeLlmDefaults();
 const decision = hubBotOpenCodeDecisionDefaults();
 const label = 'OpenCode Zen (무료 모델)';
 hubBotChooseOpenCode($('hubbotApiProvider'), label);
 applyHubBotProviderDefaults();
 if ($('hubbotApiBaseUrl')) $('hubbotApiBaseUrl').value = llm.baseUrl;
 if ($('hubbotApiModel')) $('hubbotApiModel').value = llm.model;
 hubBotChooseOpenCode($('hubbotDecisionProvider'), label);
 applyHubBotDecisionProviderDefaults();
 if ($('hubbotDecisionModel')) $('hubbotDecisionModel').value = decision.model;
 if ($('hubbotDecisionBaseUrl')) $('hubbotDecisionBaseUrl').value = decision.baseUrl;
 renderHubBotOpenCodeCard();
 setHubBotSettingsStatus(t('OpenCode 무료 기본값을 채웠습니다. 확인 후 저장해 주세요.', 'Filled the OpenCode free defaults. Review them and press Save.'), 'success');
}
function hubBotOpenCodeAuthLink(id) {
 const link = el('a', 'hubbot-auth-link');
 link.id = id;
 link.href = HUBBOT_OPENCODE_AUTH_URL;
 link.target = '_blank';
 link.rel = 'noopener noreferrer';
 // Teal-family accent that keeps WCAG AA contrast in both themes.
 link.style.color = 'var(--ktm-tab-accent-teal, var(--teal))';
 return link;
}
let hubBotOpenCodeCardParts = null;
function hubBotOpenCodeCard() {
 if (hubBotOpenCodeCardParts) return hubBotOpenCodeCardParts;
 const panel = $('hubbotPanelKey');
 if (!panel) return null;
 const card = el('div', 'hubbot-card');
 card.id = 'hubbotOpenCodeCard';
 card.setAttribute('role', 'group');
 card.setAttribute('aria-labelledby', 'hubbotOpenCodeTitle');
 const head = el('div', 'hubbot-card-head');
 const title = el('span', 'hubbot-card-title');
 title.id = 'hubbotOpenCodeTitle';
 const badge = el('span', 'hubbot-card-state');
 badge.id = 'hubbotOpenCodeBadge';
 head.append(title, badge);
 const note = el('p', 'hubbot-card-note');
 note.id = 'hubbotOpenCodeNote';
 const link = hubBotOpenCodeAuthLink('hubbotOpenCodeAuthLink');
 const actions = el('div', 'hubbot-ops-actions');
 const applyBtn = el('button', 'primary');
 applyBtn.type = 'button';
 applyBtn.id = 'hubbotOpenCodeApplyBtn';
 const applyLbl = el('span', 'kub-lbl');
 applyBtn.append(createKubaiIcon('key', { size: 'sm' }), applyLbl);
 applyBtn.addEventListener('click', () => { applyHubBotOpenCodeDefaults(); });
 actions.append(applyBtn);
 card.append(head, note, link, actions);
 card.hidden = true;
 const grid = panel.querySelector('.hubbot-field-grid');
 if (grid) panel.insertBefore(card, grid);
 else panel.append(card);
 hubBotOpenCodeCardParts = { card, title, badge, note, link, applyLbl };
 return hubBotOpenCodeCardParts;
}
let hubBotOpenCodeDecisionParts = null;
function hubBotOpenCodeDecisionRow() {
 if (hubBotOpenCodeDecisionParts) return hubBotOpenCodeDecisionParts;
 const section = $('hubbotDecisionSection');
 if (!section) return null;
 const row = el('div', 'hubbot-decision-strip');
 row.id = 'hubbotOpenCodeDecisionRow';
 row.setAttribute('role', 'group');
 row.setAttribute('aria-label', t('OpenCode 무료 모델 안내', 'OpenCode free model guide'));
 const note = el('span', 'hubbot-decision-metric');
 note.id = 'hubbotOpenCodeDecisionNote';
 const link = hubBotOpenCodeAuthLink('hubbotOpenCodeDecisionLink');
 const btn = el('button');
 btn.type = 'button';
 btn.id = 'hubbotOpenCodeDecisionApplyBtn';
 const btnLbl = el('span');
 btn.append(btnLbl);
 btn.addEventListener('click', () => { applyHubBotOpenCodeDefaults(); });
 row.append(note, link, btn);
 row.hidden = true;
 const stats = $('hubbotDecisionStats');
 if (stats) section.insertBefore(row, stats);
 else section.append(row);
 hubBotOpenCodeDecisionParts = { row, note, link, btnLbl };
 return hubBotOpenCodeDecisionParts;
}
let hubBotOpenCodeWired = false;
function hubBotWireOpenCodeListeners() {
 if (hubBotOpenCodeWired) return;
 hubBotOpenCodeWired = true;
 const llmSel = $('hubbotApiProvider');
 if (llmSel) llmSel.addEventListener('change', () => { renderHubBotOpenCodeCard(); });
 const decSel = $('hubbotDecisionProvider');
 if (decSel) decSel.addEventListener('change', () => { renderHubBotOpenCodeCard(); });
}
function renderHubBotOpenCodeCard() {
 hubBotWireOpenCodeListeners();
 const parts = hubBotOpenCodeCard();
 if (parts) {
  const visible = hubBotOpenCodeCardVisible();
  parts.card.hidden = !visible;
  if (visible) {
   const llm = hubBotOpenCodeLlmDefaults();
   const decision = hubBotOpenCodeDecisionDefaults();
   parts.title.textContent = t('OpenCode Zen (무료 모델)', 'OpenCode Zen (free models)');
   parts.badge.textContent = t('무료 기본값', 'Free defaults');
   parts.note.textContent = t(
    'OpenCode에 가입·로그인한 뒤 API 키를 붙여넣어 연결하거나, 키 없이 무료 기본 모델로 바로 시작할 수 있습니다. 무료 기본값: LLM ' + llm.model + ' · 빠른 판단 ' + decision.model + '.',
    'Sign up or sign in to OpenCode and paste an API key, or start right away with the free models. Free defaults: LLM ' + llm.model + ' · decision ' + decision.model + '.'
   );
   parts.link.textContent = t('OpenCode 가입 / 로그인 열기', 'Open OpenCode sign up / sign in') + ' · ' + HUBBOT_OPENCODE_AUTH_URL;
   parts.applyLbl.textContent = t('무료 기본값 사용', 'Use free defaults');
  }
 }
 const rowParts = hubBotOpenCodeDecisionRow();
 if (rowParts) {
  const visible = hubBotSelectedOpenCodeDecision() || hubBotDecisionUnconfigured();
  rowParts.row.hidden = !visible;
  if (visible) {
   const decision = hubBotOpenCodeDecisionDefaults();
   rowParts.note.textContent = t(
    '무료 디시전 ' + decision.model + ' · 키 없이 바로 시작, 가입 후 API 키 연결 가능.',
    'Free decision ' + decision.model + ' · start keyless, or link an API key after signing up.'
   );
   rowParts.link.textContent = t('OpenCode 가입 / 로그인', 'OpenCode sign up / sign in');
   rowParts.btnLbl.textContent = t('무료 기본값 사용', 'Use free defaults');
  }
 }
}
// --- OpenCode Zen free defaults & signup link (end) ---
