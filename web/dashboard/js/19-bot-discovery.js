// --- Task #258: Guided bot discovery (ask the bot first, show one tailored path) ---
// Pure DOM construction only (textContent + createElement); no embedded tokens.
// Reuses buildPeersOpenBotSnippet / buildPeersHeadlessSnippet / buildPeersHermesSnippet
// so every shell command matches the real Go peers CLI flags and writes hub.env (0600).
// Also holds the single-source Claude app connection guide reused by Task #259.

const BOT_DISCOVERY_FIRST_BLOCK_KO = [
 'Openhubbot이 너를 어떻게 연결할지 알아보려고 해. 아직 아무것도 설치하거나 실행하지 마. 아래 칸을 채워서 답해 줘. 모르면 \'모름\'이라고 쓰고, 추측하지 마. 비밀번호, 토큰, API 키, 이메일, 집·회사 주소는 쓰지 마.',
 '[봇 확인]',
 '제품 이름:',
 '사용자가 너에게 말을 거는 곳: 휴대폰 앱 / 웹사이트 / 컴퓨터 앱 / 터미널',
 '사용자가 설정에서 외부 MCP 서버 주소를 추가할 수 있나: 예 / 아니오 / 모름',
 '명령을 실행할 수 있나: 예 / 아니오 / 모름',
 '그 컴퓨터는 대화가 끝나도 계속 켜져 있나: 예 / 아니오 / 모름',
 '비밀값을 대화 밖에 안전하게 저장할 수 있나: 예 / 아니오 / 모름',
 '정해진 시간에 스스로 실행할 수 있나, 가장 짧은 간격은:',
 '이 컴퓨터에서 봇 여러 개를 직접 만들어 돌리나: 예 / 아니오 / 모름',
 '[끝]',
].join('\n');

const BOT_DISCOVERY_FIRST_BLOCK_EN = [
 'Openhubbot wants to figure out how to connect you. Do not install or run anything yet. Fill in the fields below. Write "unknown" if you are not sure, and never guess. Do not include passwords, tokens, API keys, emails, or personal addresses.',
 '[bot check]',
 'Product name:',
 'Where the user talks to you: mobile app / website / desktop app / terminal',
 'Can the user add an external MCP server URL in settings: yes / no / unknown',
 'Can you run shell commands: yes / no / unknown',
 'Does that computer stay on after the chat ends: yes / no / unknown',
 'Can you store secrets safely outside chat: yes / no / unknown',
 'Can you run on a schedule, and what is the shortest interval:',
 'Do you create and run multiple bots on this computer: yes / no / unknown',
 '[end]',
].join('\n');

// Single-source Claude app connection guide (shared with Task #259).
// Steps never embed a hub token; OAuth login happens separately at approval.
const CLAUDE_CONNECT_GUIDE_SOURCE = Object.freeze({
 id: 'claude',
 stepsKo: Object.freeze([
  '웹에서 연결할 Claude 계정으로 로그인',
  'Customize > Connectors > Add > Add custom connector 열기',
  '허브 주소 뒤에 /mcp를 붙여 넣고 Continue (허브 토큰은 여기 넣지 않음)',
  'Add, 이어서 Connect 클릭',
  '허브 승인 화면에서 계정마다 다른 봇 이름을 적고 승인 (미로그인 시 같은 화면에서 허브 토큰 입력)',
  'Claude 대화창에 "연결된 봇 목록 보여줘"라고 보내 새 이름이 온라인으로 보이면 완료',
 ]),
 stepsEn: Object.freeze([
  'Sign in to the target Claude account on the web',
  'Open Customize > Connectors > Add > Add custom connector',
  'Paste the hub URL ending with /mcp and click Continue (do not paste any hub token here)',
  'Click Add, then Connect',
  'On the hub approval screen, enter a unique bot name per account and approve (or enter the hub token there if signed out)',
  'Ask "List connected bots" in Claude and confirm the new bot name appears online',
 ]),
 limitsKo: Object.freeze([
  '허브가 Claude를 먼저 깨울 수 없습니다.',
  '90분 접속이 없으면 오프라인으로 표시됩니다(고장 아님).',
  '한 계정의 모든 대화가 받은함 1개를 함께 씁니다.',
  '30일 미사용 또는 허브 토큰 교체 시 다시 로그인합니다.',
 ]),
 limitsEn: Object.freeze([
  'The hub cannot wake Claude proactively.',
  'Idle for 90 minutes displays offline (not a failure).',
  'All chats on one Claude account share one inbox.',
  'Reconnect after 30 days idle or after rotating the hub token.',
 ]),
 menuNoteKo: 'Claude 메뉴 이름은 12-28 공식 문서 기준이며 변경될 수 있습니다.',
 menuNoteEn: 'Claude menu labels match official docs as of 2026-12-28 and may change.',
});

const BOT_DISCOVERY_PRODUCT_CHOICES = Object.freeze([
 Object.freeze({ value: '', ko: '모름 / 기타', en: 'Unknown / other' }),
 Object.freeze({ value: 'Claude', ko: 'Claude 앱', en: 'Claude app' }),
 Object.freeze({ value: 'OpenBot', ko: 'OpenBot', en: 'OpenBot' }),
 Object.freeze({ value: 'Hermes', ko: 'Hermes', en: 'Hermes' }),
 Object.freeze({ value: 'Claude Code', ko: 'Claude Code · 코딩 CLI', en: 'Claude Code / coding CLI' }),
 Object.freeze({ value: 'Muse', ko: 'Muse', en: 'Muse' }),
 Object.freeze({ value: 'GrokBot', ko: 'GrokBot', en: 'GrokBot' }),
 Object.freeze({ value: 'Pickle', ko: '피클 · 부이 (앱봇)', en: 'Pickle / Bui (app bot)' }),
]);

// 5-question fallback diagnostic (mirrors #16257 fields; Q4 is the key safety split).
const BOT_DISCOVERY_QUESTIONS = Object.freeze([
 Object.freeze({
  key: 'surface',
  titleKo: '질문 1/5: 어디서 이 봇에게 말을 거나요?',
  titleEn: 'Question 1/5: Where do you talk to this bot?',
  options: Object.freeze([
   Object.freeze({ value: 'mobile', ko: '휴대폰 앱', en: 'Mobile app' }),
   Object.freeze({ value: 'web', ko: '웹사이트', en: 'Website' }),
   Object.freeze({ value: 'desktop', ko: '컴퓨터 앱', en: 'Desktop app' }),
   Object.freeze({ value: 'terminal', ko: '터미널', en: 'Terminal' }),
   Object.freeze({ value: 'api', ko: '대화창 없음 (API)', en: 'No chat UI (API)' }),
  ]),
 }),
 Object.freeze({
  key: 'mcp',
  titleKo: '질문 2/5: 설정에서 외부 MCP 서버 주소를 추가할 수 있나요?',
  titleEn: 'Question 2/5: Can you add an external MCP server URL in settings?',
  options: Object.freeze([
   Object.freeze({ value: 'yes', ko: '예', en: 'Yes' }),
   Object.freeze({ value: 'no', ko: '아니오', en: 'No' }),
   Object.freeze({ value: 'unknown', ko: '모름', en: 'Unknown' }),
  ]),
 }),
 Object.freeze({
  key: 'cmd',
  titleKo: '질문 3/5: 명령을 실행할 수 있나요?',
  titleEn: 'Question 3/5: Can it run shell commands?',
  options: Object.freeze([
   Object.freeze({ value: 'yes', ko: '예', en: 'Yes' }),
   Object.freeze({ value: 'no', ko: '아니오', en: 'No' }),
   Object.freeze({ value: 'unknown', ko: '모름', en: 'Unknown' }),
  ]),
 }),
 Object.freeze({
  key: 'alwaysOn',
  titleKo: '질문 4/5: 그 컴퓨터는 대화가 끝나도 계속 켜져 있나요?',
  titleEn: 'Question 4/5: Does that computer stay on after chat ends?',
  options: Object.freeze([
   Object.freeze({ value: 'yes', ko: '예', en: 'Yes' }),
   Object.freeze({ value: 'no', ko: '아니오', en: 'No' }),
   Object.freeze({ value: 'unknown', ko: '모름', en: 'Unknown' }),
  ]),
 }),
 Object.freeze({
  key: 'extras',
  titleKo: '질문 5/5: 추가로 해당하는 기능이 있나요?',
  titleEn: 'Question 5/5: Any extra capabilities?',
  options: Object.freeze([
   Object.freeze({ value: 'multi', ko: '이 컴퓨터에서 봇 여러 개를 직접 만들어 돌림', en: 'Creates and runs multiple bots on this PC' }),
   Object.freeze({ value: 'scheduled', ko: '자동 주기 실행', en: 'Runs on a schedule' }),
   Object.freeze({ value: 'secret', ko: '비밀값 외부 안전 저장', en: 'Stores secrets safely' }),
   Object.freeze({ value: 'none', ko: '모름 / 해당 없음', en: 'Unknown / none' }),
  ]),
 }),
]);

let bdMode = 'discover';
let bdStep = 1;
let bdQuizIdx = 0;
let bdQuizProduct = '';
let bdQuizAnswers = {};
let bdLastResult = null;
let bdAliasEdited = false;
// Snapshot captured when the user confirms step 2, so step 4 can tell a newly
// connected bot apart from an already-existing online bot with the same name.
let bdBaselinePeerIds = new Set();
let bdConfirmStartedAt = 0;
let bdTestSendState = '';
let bdTestSendNote = '';
let bdAskedClarify = new Set();

function botDiscoveryContainsSecret(raw) {
 const s = String(raw || '');
 if (!s) return false;
 return /(?:sk-[a-z0-9_-]{8,}|xai-[a-z0-9_-]{8,}|ohb_pt_[a-z0-9_-]{10,}|gh[opsur]_[a-z0-9]{10,}|github_pat_[a-z0-9_]{10,}|xox[a-z]-[a-z0-9-]{10,}|AIza[a-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY|glpat-[a-z0-9_-]{10,}|AKIA[0-9A-Z]{12,}|bearer\s+\S{10,}|(?:api[_-]?key|password|secret|token|비밀번호|토큰)\s*[:=]\s*["']?(?!(?:모름|unknown|예|아니오|yes|no|true|false)(?:\s|$))[^\s"']{6,}|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})/i.test(s);
}

function bdNormBool(val) {
 const s = String(val || '').trim().toLowerCase();
 if (!s || s === '모름' || s === 'unknown' || s === 'n/a') return 'unknown';
 if (/^(?:예|네|yes|true|가능|지원)/.test(s)) return 'yes';
 if (/^(?:아니오|아니요|no|false|불가|미지원|없음)/.test(s)) return 'no';
 if (/\d+\s*(?:초|분|시간|s|m|h|sec|min|hour)/i.test(s)) return 'yes';
 return 'unknown';
}

function bdNormSurface(val) {
 const s = String(val || '').trim().toLowerCase();
 if (!s) return 'unknown';
 if (s.includes('대화창 없음') || s.includes('no chat') || /^api(?:\b|[\s/:,(]|$)/.test(s)) return 'api';
 if (s.includes('터미널') || s.includes('terminal') || s.includes('cli')) return 'terminal';
 if (s.includes('휴대폰') || s.includes('모바일') || s.includes('mobile')) return 'mobile';
 if (s.includes('컴퓨터') || s.includes('데스크톱') || s.includes('desktop')) return 'desktop';
 if (s.includes('웹') || s.includes('web')) return 'web';
 return 'unknown';
}

// Strict block parser: reads ONLY known fields inside [봇 확인]...[끝].
// Everything outside the block or extra instructions inside values are ignored.
function parseBotDiscoveryReply(raw) {
 const src = String(raw || '');
 const blockMatch = /\[(?:봇 확인|bot check)\]([\s\S]*?)\[(?:끝|end)\]/i.exec(src);
 if (!blockMatch) return { ok: false, reason: 'no_block', fields: null };
 const out = {
  product: '',
  surface: 'unknown',
  mcp: 'unknown',
  cmd: 'unknown',
  alwaysOn: 'unknown',
  secretStore: 'unknown',
  scheduled: 'unknown',
  multiBot: 'unknown',
 };
 let matched = 0;
 const lines = blockMatch[1].split(/\r?\n/);
 for (const rawLine of lines) {
  const line = rawLine.trim();
  const idx = line.indexOf(':');
  if (idx <= 0) continue;
  const k = line.slice(0, idx).trim().toLowerCase();
  const v = line.slice(idx + 1).trim().slice(0, 120);
  if (!v) continue;
  if (k.includes('제품 이름') || k === 'product name') { out.product = v; matched += 1; }
  else if (k.includes('말을 거는 곳') || k.includes('where the user talks')) { out.surface = bdNormSurface(v); matched += 1; }
  else if (k.includes('외부 mcp') || k.includes('external mcp')) { out.mcp = bdNormBool(v); matched += 1; }
  else if (k.includes('명령을 실행') || k.includes('shell commands')) { out.cmd = bdNormBool(v); matched += 1; }
  else if (k.includes('계속 켜져') || k.includes('stay on')) { out.alwaysOn = bdNormBool(v); matched += 1; }
  else if (k.includes('비밀값') || k.includes('secrets safely')) { out.secretStore = bdNormBool(v); matched += 1; }
  else if (k.includes('정해진 시간') || k.includes('schedule')) { out.scheduled = bdNormBool(v); matched += 1; }
  else if (k.includes('여러 봇') || k.includes('봇 여러 개') || k.includes('multiple bots')) { out.multiBot = bdNormBool(v); matched += 1; }
 }
 if (matched < 2) return { ok: false, reason: 'too_few_fields', fields: out };
 return { ok: true, reason: '', fields: out };
}

function classifyBotDiscovery(fields) {
 if (!fields) return { branch: 'unknown', rule: 'no_fields', baseAlias: 'Bot', registerKind: 'service', servicePreset: 'web' };
 const prod = String(fields.product || '').toLowerCase();
 const surface = fields.surface || 'unknown';
 const mcp = fields.mcp || 'unknown';
 const cmd = fields.cmd || 'unknown';
 const alwaysOn = fields.alwaysOn || 'unknown';
 const secretStore = fields.secretStore || 'unknown';
 const scheduled = fields.scheduled || 'unknown';
 const multiBot = fields.multiBot || 'unknown';

 // Strict API surface (no chat UI / leading "API") stays ahead of product names.
 if (surface === 'api') {
  return { branch: 'api', rule: 'Q1=api', baseAlias: 'API-Bot', registerKind: 'service', servicePreset: 'openai' };
 }
 // Check known products FIRST so long explanatory answers (e.g. "(API 서버 경유)" or
 // "협업" read as multi-bot) never override the real product guide.
 if (prod.includes('hermes')) {
  return { branch: 'hermes', rule: 'product=hermes', baseAlias: 'Hermes', registerKind: 'hermes', servicePreset: '' };
 }
 if (prod.includes('openbot')) {
  return { branch: 'openbot', rule: 'product=openbot', baseAlias: 'OpenBot-Host', registerKind: 'openbot', servicePreset: '' };
 }
 if (prod.includes('claude code')) {
  return { branch: 'cli', rule: 'product=claude-code', baseAlias: 'Coding-CLI-Bot', registerKind: 'peer', servicePreset: '' };
 }
 // Known AI app or MCP app on ephemeral sandbox (Q4=no prevents PC misrouting).
 // Uses neutral default alias "Claude" so it works for every hub, not one tenant.
 if (prod.includes('claude') && !prod.includes('claude code') && surface !== 'terminal' && alwaysOn !== 'yes') {
  return { branch: 'claude', rule: 'product=claude,Q4!=yes', baseAlias: 'Claude', registerKind: 'service', servicePreset: 'mcp' };
 }
 if (prod.includes('pickle') || prod.includes('피클') || /\bbui\b/.test(prod) || prod.includes('부이')) {
  return { branch: 'pickle', rule: 'product=pickle', baseAlias: 'Pickle', registerKind: 'service', servicePreset: 'pickle' };
 }
 if (/\bmuse\b/.test(prod) || prod.includes('뮤즈')) {
  return { branch: 'muse', rule: 'product=muse', baseAlias: 'Muse', registerKind: 'service', servicePreset: 'muse' };
 }
 if (prod.includes('grok') && surface !== 'terminal' && !/\bcli\b/.test(prod)) {
  return { branch: 'rest', rule: 'product=grokbot', baseAlias: 'GrokBot', registerKind: 'service', servicePreset: 'grokbot' };
 }
 // Fallback capability rules only when product name does not identify a known guide.
 if (alwaysOn === 'yes' && multiBot === 'yes') {
  return { branch: 'openbot', rule: 'Q4=yes,Q5=multi', baseAlias: 'OpenBot-Host', registerKind: 'openbot', servicePreset: '' };
 }
 if (mcp === 'yes' && alwaysOn === 'no') {
  return { branch: 'mcp', rule: 'Q2=yes,Q4=no', baseAlias: 'MCP-Bot', registerKind: 'service', servicePreset: 'mcp' };
 }
 if (surface === 'terminal' || (cmd === 'yes' && alwaysOn === 'yes')) {
  return { branch: 'cli', rule: 'Q1=terminal|Q3=yes,Q4=yes', baseAlias: 'Coding-CLI-Bot', registerKind: 'peer', servicePreset: '' };
 }
 if (mcp === 'yes' && cmd !== 'yes') {
  return { branch: 'mcp', rule: 'Q2=yes,Q3!=yes', baseAlias: 'MCP-Bot', registerKind: 'service', servicePreset: 'mcp' };
 }
 if (secretStore === 'yes' || scheduled === 'yes') {
  return { branch: 'rest', rule: 'Q5=secret|scheduled', baseAlias: 'Cloud-Bot', registerKind: 'service', servicePreset: 'web' };
 }
 // Honest uncertainty: pick ONE targeted clarifying question before falling back to manual.
 let needsQuestion = null;
 if (alwaysOn === 'unknown' && (mcp === 'yes' || cmd === 'yes')) {
  needsQuestion = 'alwaysOn';
 } else if (mcp === 'unknown') {
  needsQuestion = 'mcp';
 } else if (cmd === 'unknown') {
  needsQuestion = 'cmd';
 } else if (alwaysOn === 'yes' && multiBot === 'unknown') {
  needsQuestion = 'multiBot';
 }
 return { branch: 'unknown', rule: 'insufficient_signals', needsQuestion, baseAlias: 'Bot', registerKind: 'service', servicePreset: 'web' };
}

function suggestUniqueBotAlias(baseAlias) {
 const raw = String(baseAlias || 'Bot').trim() || 'Bot';
 const taken = new Set();
 const list = typeof peers === 'function' ? peers() : [];
 for (const p of list) {
  const a = String(p && p.alias ? p.alias : '').trim().toLowerCase();
  if (a) taken.add(a);
 }
 if (!taken.has(raw.toLowerCase())) return raw;
 for (let n = 2; n < 100; n += 1) {
  const cand = /^[A-Za-z0-9_-]+$/.test(raw) ? `${raw}-${n}` : `${raw}${n}`;
  if (!taken.has(cand.toLowerCase())) return cand;
 }
 return `${raw}-${Date.now().toString().slice(-3)}`;
}

// Pure completion evaluator: distinguishes a brand-new online peer from a
// pre-existing online peer that merely shares the requested alias.
function evaluateBotDiscoveryConnection(opts = {}) {
 const targetAlias = String(opts.targetAlias || '').trim().toLowerCase();
 const peerList = Array.isArray(opts.peers) ? opts.peers : [];
 const baselineIds = opts.baselineIds instanceof Set ? opts.baselineIds : new Set();
 const startedAt = Number(opts.startedAt || 0);
 if (!targetAlias) return { state: 'waiting', peer: null };
 const matches = peerList.filter(p => String(p && p.alias ? p.alias : '').trim().toLowerCase() === targetAlias);
 if (!matches.length) return { state: 'waiting', peer: null };
 const isNew = p => {
  if (!baselineIds.has(String(p.id || ''))) return true;
  const regMs = Date.parse(String(p.registered_at || ''));
  return startedAt > 0 && Number.isFinite(regMs) && regMs >= startedAt - 5000;
 };
 const freshOnline = matches.find(p => isNew(p) && p.status === 'online');
 if (freshOnline) return { state: 'connected_new', peer: freshOnline };
 const freshOffline = matches.find(p => isNew(p));
 if (freshOffline) return { state: 'registered_offline', peer: freshOffline };
 const existing = matches.find(p => p.status === 'online') || matches[0];
 return { state: 'collision_existing', peer: existing };
}

function bdHubOrigin() {
 try { return String(window.location && window.location.origin ? window.location.origin : '').replace(/\/+$/, ''); }
 catch { return 'https://<your-hub>'; }
}

function bdHubAuthNeeded() {
 if (typeof hasHubAuthConfigured === 'function') return Boolean(hasHubAuthConfigured());
 return true;
}

function bdClear(el) {
 while (el.firstChild) el.removeChild(el.firstChild);
}

function bdEl(tag, cls, txt) {
 const node = document.createElement(tag);
 if (cls) node.className = cls;
 if (txt !== undefined && txt !== null) node.textContent = String(txt);
 return node;
}

function bdCopyValue(value, okMsg) {
 const textVal = String(value || '');
 if (navigator && navigator.clipboard && navigator.clipboard.writeText) {
  navigator.clipboard.writeText(textVal).then(
   () => { if (typeof status === 'function') status('bdInlineStatus', okMsg || t('복사했습니다.', 'Copied.')); },
   () => { if (typeof status === 'function') status('bdInlineStatus', t('선택해서 복사해 주세요.', 'Select and copy manually.')); }
  );
 } else if (typeof status === 'function') {
  status('bdInlineStatus', t('선택해서 복사해 주세요.', 'Select and copy manually.'));
 }
}

async function bdCopyHubToken() {
 try {
  if (typeof isCookieOnlyHubSession === 'function' && isCookieOnlyHubSession() && typeof promptForMasterToken === 'function') {
   promptForMasterToken();
   return;
  }
  if (typeof ensureMcpTokenLoaded === 'function') await ensureMcpTokenLoaded();
  const raw = typeof effectiveMcpToken === 'function' ? effectiveMcpToken() : '';
  const tok = typeof stripBearerPrefix === 'function' ? stripBearerPrefix(raw) : String(raw || '').replace(/^Bearer\s+/i, '').trim();
  if (!tok) {
   if (typeof promptForMasterToken === 'function' && typeof isCookieOnlyHubSession === 'function' && isCookieOnlyHubSession()) {
    promptForMasterToken();
    return;
   }
   if (typeof status === 'function') status('bdInlineStatus', t('저장된 허브 토큰이 없습니다. 허브 서버의 ~/.peers-bridge/hub.env에서 확인해 주세요.', 'No saved hub token in this browser. Check ~/.peers-bridge/hub.env on the hub server.'));
   return;
  }
  bdCopyValue(tok, t('허브 토큰을 복사했습니다. 프롬프트 본문이 아닌 비밀 입력란에만 붙여넣으세요.', 'Hub token copied. Paste only into a secret field or env file.'));
 } catch {
  if (typeof status === 'function') status('bdInlineStatus', t('허브 토큰을 읽지 못했습니다.', 'Could not read the hub token.'));
 }
}

function bdBuildInstallCommand(kind, origin, alias, tokenOverride) {
 const authOn = bdHubAuthNeeded();
 const hasRealToken = typeof tokenOverride === 'string' && tokenOverride.trim().length > 0;
 const opts = hasRealToken
  ? { origin, label: alias, includeToken: true, token: tokenOverride.trim() }
  : { origin, label: alias, includeToken: false, token: authOn ? '<YOUR_HUB_TOKEN>' : '' };
 if (kind === 'openbot' && typeof buildPeersOpenBotSnippet === 'function') {
  return buildPeersOpenBotSnippet(opts);
 }
 if (kind === 'hermes' && typeof buildPeersHermesSnippet === 'function') {
  return buildPeersHermesSnippet(opts);
 }
 if (typeof buildPeersHeadlessSnippet === 'function') {
  return buildPeersHeadlessSnippet({ ...opts, cli: 'auto' });
 }
 // Standalone fallback matching exact Go peers CLI flags (never --hub / --host).
 const flag = kind === 'openbot' ? '--openbot' : (kind === 'hermes' ? '--hermes' : '--headless auto --setup-mcp');
 const envLines = [`CLAUDE_PEERS_BROKER_URL=${origin}`];
 if (authOn) envLines.push(`CLAUDE_PEERS_BROKER_AUTH=${hasRealToken ? tokenOverride.trim() : '<YOUR_HUB_TOKEN>'}`);
 const printfLine = 'printf \'%s\\n\' ' + envLines.map(v => `'${String(v).replace(/'/g, "'\\''")}'`).join(' ') + ' > ~/.peers-bridge/hub.env';
 const safeAlias = `'${String(alias).replace(/'/g, "'\\''")}'`;
 return [
  '# 1) Write ~/.peers-bridge/hub.env (chmod 600), 2) install peers CLI, 3) connect',
  'mkdir -p ~/.peers-bridge &&',
  'touch ~/.peers-bridge/hub.env &&',
  'chmod 600 ~/.peers-bridge/hub.env &&',
  printfLine + ' &&',
  'curl -fsSL ' + origin + '/api/bundle/install.sh | sh &&',
  'PEERS_BIN="$(command -v peers || echo "$HOME/.local/bin/peers")" &&',
  `"$PEERS_BIN" connect --env-file ~/.peers-bridge/hub.env ${flag} --name ${safeAlias}`,
 ].join('\n');
}

async function bdCopyInstallCommandWithToken(kind, origin, alias) {
 try {
  if (typeof isCookieOnlyHubSession === 'function' && isCookieOnlyHubSession() && typeof promptForMasterToken === 'function') {
   promptForMasterToken();
   return;
  }
  if (typeof ensureMcpTokenLoaded === 'function') await ensureMcpTokenLoaded();
  const raw = typeof effectiveMcpToken === 'function' ? effectiveMcpToken() : '';
  const tok = typeof stripBearerPrefix === 'function' ? stripBearerPrefix(raw) : String(raw || '').replace(/^Bearer\s+/i, '').trim();
  if (!tok) {
   if (typeof status === 'function') status('bdInlineStatus', t('저장된 허브 토큰이 없습니다. 허브 서버의 ~/.peers-bridge/hub.env에서 확인해 주세요.', 'No saved hub token in this browser. Check ~/.peers-bridge/hub.env on the hub server.'));
   return;
  }
  const fullCmd = bdBuildInstallCommand(kind, origin, alias, tok);
  bdCopyValue(fullCmd, t('토큰까지 채운 명령을 복사했습니다. 화면에는 가려 두었으며 터미널에만 붙여넣으세요.', 'Command with token copied. It stays masked on screen; paste only into your terminal.'));
 } catch {
  if (typeof status === 'function') status('bdInlineStatus', t('토큰을 채운 명령을 만들지 못했습니다.', 'Could not build the command with token.'));
 }
}

function bdBranchSummary(res) {
 const origin = bdHubOrigin() || 'https://<your-hub>';
 const alias = (res && res.suggestedAlias) || 'Bot';
 const authOn = bdHubAuthNeeded();
 const guideCurl = authOn
  ? `curl -sS -H "Authorization: Bearer <YOUR_HUB_TOKEN>" -H "User-Agent: peers-bridge/1.0" "${origin}/guide?format=md"`
  : `curl -sS -H "User-Agent: peers-bridge/1.0" "${origin}/guide?format=md"`;
 const map = {
  claude: {
   headlineKo: `Claude 앱이에요. 내 컴퓨터에 설치할 것은 없어요. 이름은 ${alias}로 할게요.`,
   headlineEn: `This is the Claude app. No local install needed. Suggested name: ${alias}.`,
   reasonKo: '명령 실행이 예여도 대화가 끝나면 계속 켜져 있지 않아 AI 앱 로그인 연결로 분류했습니다.',
   reasonEn: 'Because the host does not stay on after the chat ends, this routes to AI app OAuth instead of PC install.',
   methodKo: 'AI 앱 OAuth (/mcp)',
   methodEn: 'AI app OAuth (/mcp)',
   installKo: '설치 없음',
   installEn: 'None',
   sourceKo: '업무 #259 가이드 ①~⑥',
   sourceEn: 'Task #259 guide 1-6',
   steps: (lang === 'en' ? CLAUDE_CONNECT_GUIDE_SOURCE.stepsEn : CLAUDE_CONNECT_GUIDE_SOURCE.stepsKo).map((s, i) => ({
    title: `${i + 1}. ${s}`,
    code: i === 2 ? `${origin}/mcp` : (i === 4 ? alias : (i === 5 ? (lang === 'en' ? 'List connected bots' : '연결된 봇 목록 보여줘') : '')),
    note: i === 2
     ? t('이 칸에는 주소만 넣습니다. 허브 토큰은 넣지 않습니다.', 'Paste only the URL here. Never paste a hub token here.')
     : (i === 4
      ? t(`승인 화면 기본값 대신 위 제안 이름(${alias})을 붙여넣어야 기존 봇과 합쳐지지 않습니다.`, `Replace the default name on the approval screen with ${alias} so it stays separate from existing bots.`)
      : ''),
   })),
   limits: lang === 'en' ? CLAUDE_CONNECT_GUIDE_SOURCE.limitsEn : CLAUDE_CONNECT_GUIDE_SOURCE.limitsKo,
   extraNote: t(CLAUDE_CONNECT_GUIDE_SOURCE.menuNoteKo, CLAUDE_CONNECT_GUIDE_SOURCE.menuNoteEn),
  },
  openbot: {
   headlineKo: `OpenBot 호스트예요. 같은 PC의 여러 봇을 한 번에 붙일 수 있어요.`,
   headlineEn: `This is an OpenBot host. Connect multiple bots on this PC in one step.`,
   reasonKo: '상시 켜진 컴퓨터에서 여러 봇을 함께 관리하므로 호스트 연결 1회로 하위 봇을 자동 탐색합니다.',
   reasonEn: 'Always-on multi-bot host: register once to discover child bots automatically.',
   methodKo: 'OpenBot 호스트',
   methodEn: 'OpenBot Host',
   installKo: '설치 + 토큰 + 연결',
   installEn: 'Install + token + connect',
   sourceKo: 'peers connect --openbot',
   sourceEn: 'peers connect --openbot',
   steps: [
    {
     title: t('1. 아래 명령으로 접속정보(hub.env 600) 저장 → 설치 → OpenBot 연결', '1. Save hub.env (600), install peers CLI, and connect OpenBot'),
     code: bdBuildInstallCommand('openbot', origin, alias),
     note: authOn
      ? t('화면에는 토큰이 가려져 있습니다. 아래 [토큰 포함 명령 복사] 버튼으로 바로 실행할 수 있는 명령을 복사하세요.', 'The token stays masked on screen. Use the button below to copy the ready-to-run command with your token filled in.')
      : t('이 허브는 인증이 꺼져 있어 토큰 줄을 생략했습니다.', 'Hub auth is off, so the token line is omitted.'),
     copyTokenCmd: authOn ? { kind: 'openbot', origin, alias } : null,
     copyToken: authOn,
    },
    { title: t('2. 허브가 새 호스트와 하위 봇을 등록하면 다음 단계에서 온라인 확인', '2. Verify the new host and child bots in the next step'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  hermes: {
   headlineKo: `Hermes 에이전트예요. 로컬 API 브리지로 바로 붙일 수 있어요.`,
   headlineEn: `This is a Hermes agent. Connect via its local API bridge.`,
   reasonKo: 'Hermes 제품으로 확인되어 기존 검증된 설치·토큰·연결 스크립트를 안내합니다.',
   reasonEn: 'Detected Hermes: uses the verified install, hub.env, and connect script.',
   methodKo: 'Hermes 브리지 (--hermes)',
   methodEn: 'Hermes bridge (--hermes)',
   installKo: '설치 + 토큰 + 연결',
   installEn: 'Install + token + connect',
   sourceKo: 'peers connect --hermes',
   sourceEn: 'peers connect --hermes',
   steps: [
    {
     title: t('1. 아래 명령으로 접속정보(hub.env 600) 저장 → 설치 → Hermes 연결', '1. Save hub.env (600), install peers CLI, and connect Hermes'),
     code: bdBuildInstallCommand('hermes', origin, alias),
     note: authOn
      ? t('Hermes API Server(127.0.0.1:8642)를 먼저 켜고, 아래 [토큰 포함 명령 복사]로 실행하세요.', 'Enable Hermes API Server (127.0.0.1:8642) first, then copy the command with your token.')
      : t('Hermes API Server(127.0.0.1:8642)를 먼저 켠 뒤 실행하세요.', 'Enable Hermes API Server (127.0.0.1:8642) first.'),
     copyTokenCmd: authOn ? { kind: 'hermes', origin, alias } : null,
     copyToken: authOn,
    },
   ],
   limits: [],
   extraNote: '',
  },
  cli: {
   headlineKo: `터미널 코딩 봇이에요. 설치·토큰 저장·연결을 한 번에 진행하면 재시작해도 이어져요.`,
   headlineEn: `This is a headless CLI bot. Install, save hub.env, and connect to keep the same ID across restarts.`,
   reasonKo: '상시 켜진 터미널/서버 환경의 단일 봇으로 Go peers CLI 연결이 가장 안정적입니다.',
   reasonEn: 'Always-on terminal environment: Go peers CLI provides persistent reconnects.',
   methodKo: 'CLI 헤드리스 (--headless auto)',
   methodEn: 'CLI headless (--headless auto)',
   installKo: '설치 + 토큰 + 연결',
   installEn: 'Install + token + connect',
   sourceKo: 'v0.8.85 이어받기 지원',
   sourceEn: 'v0.8.85 resume key',
   steps: [
    {
     title: t('1. 작업 폴더 터미널에서 hub.env(600) 저장 → 설치 → 연결 실행', '1. In your project terminal, save hub.env (600), install, and connect'),
     code: bdBuildInstallCommand('cli', origin, alias),
     note: authOn
      ? t('화면에는 토큰이 가려져 있습니다. 아래 [토큰 포함 명령 복사] 버튼으로 바로 실행할 수 있는 명령을 복사하세요.', 'The token stays masked on screen. Use the button below to copy the ready-to-run command with your token filled in.')
      : t('이 허브는 인증이 꺼져 있어 토큰 줄을 생략했습니다.', 'Hub auth is off, so the token line is omitted.'),
     copyTokenCmd: authOn ? { kind: 'cli', origin, alias } : null,
     copyToken: authOn,
    },
    { title: t('2. 연결 확인 단계에서 새 온라인 봇과 시험 글 왕복 확인', '2. Verify the new online bot and test message in the final step'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  mcp: {
   headlineKo: `원격 MCP 앱이에요. 설치 없이 주소 하나만 연결하면 됩니다.`,
   headlineEn: `This is a remote MCP app. Connect with one URL and zero local install.`,
   reasonKo: '외부 MCP 서버 추가를 지원해 Streamable HTTP(POST /mcp)로 바로 연결합니다.',
   reasonEn: 'Supports external MCP servers via Streamable HTTP (POST /mcp).',
   methodKo: '원격 MCP (/mcp)',
   methodEn: 'Remote MCP (/mcp)',
   installKo: '설치 없음',
   installEn: 'None',
   sourceKo: 'Streamable HTTP',
   sourceEn: 'Streamable HTTP',
   steps: [
    { title: t('1. 앱의 MCP 서버 설정에 아래 주소 추가', '1. Add this URL in your app MCP settings'), code: `${origin}/mcp`, note: t('GET /mcp SSE는 미지원(405)이므로 POST /mcp를 사용합니다.', 'GET /mcp SSE is unsupported (405); use POST /mcp.') },
    { title: t('2. list_peers 도구로 본인 이름 확인', '2. Verify your bot name with list_peers'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  rest: {
   headlineKo: `클라우드 REST 폴링 봇이에요. 토큰을 먼저 안전하게 전달한 뒤 가이드를 열면 됩니다.`,
   headlineEn: `This is a cloud REST polling bot. Share the token safely first, then fetch the guide.`,
   reasonKo: '주기 실행 또는 외부 비밀 저장이 가능해 HTTP REST + 5분 폴링 경로를 권장합니다.',
   reasonEn: 'Supports scheduling or secret storage; HTTP REST + 5-min polling is recommended.',
   methodKo: 'HTTP REST + 폴링',
   methodEn: 'HTTP REST + polling',
   installKo: '설치 없음',
   installEn: 'None',
   sourceKo: '/guide?format=md',
   sourceEn: '/guide?format=md',
   steps: [
    {
     title: t('1. 먼저 봇의 비밀 환경변수(예: HUB_TOKEN)에 토큰을 저장', '1. Save the hub token into the bot secret store first'),
     code: '',
     note: authOn
      ? t('/guide?format=md는 토큰 없이 열면 401입니다. 아래 [허브 토큰 복사]로 복사해 채팅 본문이 아닌 봇의 비밀 설정 칸에만 저장하세요.', '/guide?format=md returns 401 without a Bearer token. Copy it via the button below and store it only in the bot secret store.')
      : t('이 허브는 인증이 꺼져 있어 토큰 없이 바로 가이드를 열 수 있습니다.', 'Hub auth is off, so the guide opens without a token.'),
     copyToken: authOn,
    },
    {
     title: t('2. Bearer 헤더를 붙여 REST 체크리스트 · curl 5종 가이드 조회', '2. Fetch the REST checklist & 5 curl examples with the Bearer header'),
     code: guideCurl,
     note: t('커스텀 User-Agent와 정확한 id / from_id 필드가 들어 있습니다.', 'Includes custom User-Agent and exact id / from_id field guidance.'),
    },
    { title: t('3. 연결 확인 단계에서 새 온라인 봇과 시험 글 왕복 확인', '3. Verify the new online bot and test message in the final step'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  pickle: {
   headlineKo: `앱봇(피클 · 부이)이에요. 기존 앱봇 전용 안내(Vault ID/PW + 5분 루틴)로 연결합니다.`,
   headlineEn: `This is an app bot (Pickle / Bui). Connect using the dedicated app-bot guide (Vault ID/PW + 5-min routine).`,
   reasonKo: '피클·부이 제품으로 확인되어 일반 웹봇이 아닌 검증된 앱봇 전용 안내로 보냅니다.',
   reasonEn: 'Detected Pickle / Bui: routes to the existing dedicated app-bot preset instead of a generic web bot.',
   methodKo: '앱봇 전용 (Vault ID/PW + 5분 루틴)',
   methodEn: 'App Bot (Vault ID/PW + 5-min routine)',
   installKo: '설치 없음',
   installEn: 'None',
   sourceKo: '기존 피클 · 부이 등록 안내',
   sourceEn: 'Existing Pickle / Bui guide',
   steps: [
    {
     title: t('1. 아래 [직접 등록 양식 열기]로 앱봇(피클 · 부이) 양식을 열고 등록', '1. Click [Open manual form] below to register with the Pickle / Bui preset'),
     code: '',
     note: t('등록 직후 나오는 토큰 없는 연결 글을 앱봇 대화창에 붙여넣고, 봇이 요청하면 Vault ID/PW 복사 버튼으로 전달하세요.', 'After registering, paste the token-free connect message into the app-bot chat and share Vault ID/PW via the copy buttons when asked.'),
    },
    { title: t('2. 등록하면 열리는 전용 안내 창에서 온라인이 됐는지 확인', '2. Check online status in the dedicated guide dialog that opens after registering'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  muse: {
   headlineKo: `Muse 봇이에요. 기존 Muse 전용 설정 프롬프트로 연결합니다.`,
   headlineEn: `This is a Muse bot. Connect using the dedicated Muse setup prompt.`,
   reasonKo: 'Muse 제품으로 확인되어 일반 REST·CLI·MCP가 아닌 전용 Muse 프리셋으로 보냅니다.',
   reasonEn: 'Detected Muse: routes to the dedicated Muse preset instead of generic REST/CLI/MCP guides.',
   methodKo: 'Muse 전용 (30초 폴링 워처)',
   methodEn: 'Muse preset (30s polling watcher)',
   installKo: '설정 프롬프트 붙여넣기',
   installEn: 'Paste setup prompt',
   sourceKo: '기존 Muse 등록 안내',
   sourceEn: 'Existing Muse guide',
   steps: [
    {
     title: t('1. 아래 [직접 등록 양식 열기]로 Muse 양식을 열고 등록', '1. Click [Open manual form] below to register with the Muse preset'),
     code: '',
     note: t('등록 직후 나오는 설정 프롬프트를 Muse 대화창에 붙여넣으세요. 토큰 파일 없이 안전한 서러게이트 커넥터로 연결됩니다.', 'Paste the setup prompt into the Muse chat. Connects via the surrogate connector without literal token files.'),
    },
    { title: t('2. 발신 중심 권장: 등록하면 열리는 전용 안내 창에서 온라인이 됐는지 확인', '2. Outbound recommended: check online status in the dedicated guide dialog that opens after registering'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  api: {
   headlineKo: `대화창이 없는 API 봇이에요. 기존 설정 양식에서 API 키만 입력하면 됩니다.`,
   headlineEn: `This is a headless API bot. Enter the API key in the standard form.`,
   reasonKo: '사용자만 아는 공급사 API 키를 비밀 입력 칸에 안전하게 저장합니다.',
   reasonEn: 'API keys are entered directly into the hub secret field by the operator.',
   methodKo: '공급사 API 직접 연동',
   methodEn: 'Direct provider API',
   installKo: '설치 없음',
   installEn: 'None',
   sourceKo: '기존 등록 양식',
   sourceEn: 'Standard form',
   steps: [
    { title: t('1. 아래 버튼으로 API 봇 입력 칸을 열어 키를 저장하세요', '1. Open the API bot form below to save the key'), code: '', note: t('키는 허브의 비밀 칸에만 입력합니다.', 'Enter keys only in the hub password field.') },
   ],
   limits: [],
   extraNote: '',
  },
  unknown: {
   headlineKo: `아직 종류를 확정하지 못했어요.`,
   headlineEn: `Could not determine the bot type yet.`,
   reasonKo: '답이 모두 모름이거나 신호가 부족해 임의로 클라우드 봇 등으로 단정하지 않습니다.',
   reasonEn: 'Because the signals are missing or all unknown, the hub will not guess a wrong setup path.',
   methodKo: '미확정',
   methodEn: 'Undetermined',
   installKo: '확인 필요',
   installEn: 'Needs check',
   sourceKo: '직접 고르기',
   sourceEn: 'Choose manually',
   steps: [],
   limits: [],
   extraNote: '',
  },
 };
 return map[res && res.branch] || map.unknown;
}

function setRegisterDialogMode(mode) {
 bdMode = mode === 'manual' ? 'manual' : 'discover';
 const rd = $('registerDialog');
 const wrap = $('botDiscoveryWrap');
 const form = $('registerForm');
 const toggle = $('registerModeToggleBtn');
 const desc = $('registerDialogDesc');
 if (!rd || !wrap || !form) return;
 const discover = bdMode === 'discover';
 wrap.hidden = !discover;
 form.hidden = discover;
 rd.classList.toggle('bd-mode-wide', discover);
 if (toggle) {
  toggle.hidden = false;
  toggle.textContent = discover
   ? t('직접 고르기 (기존 메뉴)', 'Choose manually')
   : t('봇에게 먼저 묻기', 'Ask the bot first');
 }
 if (desc) {
  desc.textContent = discover
   ? t('종류를 몰라도 괜찮습니다. 복사한 글 하나로 봇을 확인하고 맞는 안내 1개만 드립니다.', 'No need to guess the bot type. Ask it once and get one exact setup path.')
   : t('앱봇 (피클 · 부이) · 클라우드 봇 · 내 PC/서버 봇 · AI 앱 연결을 허브에 추가합니다.', 'Add app bots (Pickle/Bui), cloud bots, PC/server bots, or AI apps to the hub.');
 }
 if (discover) renderBotDiscovery();
}

function resetBotDiscovery() {
 bdStep = 1;
 bdQuizIdx = 0;
 bdQuizProduct = '';
 bdQuizAnswers = {};
 bdLastResult = null;
 bdAliasEdited = false;
 bdBaselinePeerIds = new Set();
 bdConfirmStartedAt = 0;
 bdTestSendState = '';
 bdTestSendNote = '';
 bdAskedClarify = new Set();
}

function bdEvaluateQuiz() {
 const fields = {
  product: bdQuizProduct || '',
  surface: bdQuizAnswers.surface || 'unknown',
  mcp: bdQuizAnswers.mcp || 'unknown',
  cmd: bdQuizAnswers.cmd || 'unknown',
  alwaysOn: bdQuizAnswers.alwaysOn || 'unknown',
  multiBot: bdQuizAnswers.extras === 'multi' ? 'yes' : 'unknown',
  scheduled: bdQuizAnswers.extras === 'scheduled' ? 'yes' : 'unknown',
  secretStore: bdQuizAnswers.extras === 'secret' ? 'yes' : 'unknown',
 };
 const classified = classifyBotDiscovery(fields);
 bdLastResult = {
  ...classified,
  fields,
  suggestedAlias: suggestUniqueBotAlias(classified.baseAlias),
  secretBlocked: false,
  fallback: false,
  undetermined: classified.branch === 'unknown',
 };
 bdStep = 2;
 renderBotDiscovery();
}

async function bdSendTestMessage(peer) {
 if (!peer || !peer.id) return;
 bdTestSendState = 'sending';
 bdTestSendNote = t('시험 글을 보내는 중입니다...', 'Sending test message...');
 renderBotDiscovery();
 try {
  const msgText = t('연결 확인 시험 메시지입니다. 수신되면 짧게 답해 주세요.', 'Connection test message. Please reply briefly if received.');
  await api('/api/messages', { method: 'POST', body: JSON.stringify({ to_id: peer.id, text: msgText }) });
  bdTestSendState = 'sent';
  bdTestSendNote = t('시험 글을 보냈습니다. 대화방에서 답장이 오는지 확인하면 왕복 검증까지 완료됩니다.', 'Test message sent. Check the chat room for a reply to finish round-trip verification.');
 } catch {
  bdTestSendState = 'error';
  bdTestSendNote = t('시험 글 전송에 실패했습니다. 잠시 후 다시 시도하거나 대화방에서 보내 보세요.', 'Failed to send test message. Try again or send from the chat room.');
 }
 renderBotDiscovery();
}

function renderBotDiscovery() {
 const wrap = $('botDiscoveryWrap');
 if (!wrap) return;
 const prevReplyEl = $('bdReplyInput');
 const savedReply = prevReplyEl ? prevReplyEl.value : '';
 bdClear(wrap);

 // Stepper
 const stepper = bdEl('div', 'bd-stepper');
 stepper.setAttribute('role', 'group');
 stepper.setAttribute('aria-label', t('등록 진행 단계', 'Setup steps'));
 const labels = [
  t('봇에게 물어보기', 'Ask the bot'),
  t('결과 확인', 'Confirm'),
  t('맞춤 연결', 'Connect'),
  t('연결 완료', 'Done'),
 ];
 labels.forEach((lbl, idx) => {
  const n = idx + 1;
  const pill = bdEl('button', 'bd-step-pill' + (n < bdStep ? ' is-done' : ''));
  pill.type = 'button';
  if (n === bdStep) pill.setAttribute('aria-current', 'step');
  pill.append(bdEl('span', 'bd-step-num', String(n)), bdEl('span', '', lbl));
  pill.addEventListener('click', () => {
   const canJump3 = n === 3 && bdLastResult && !bdLastResult.secretBlocked && !bdLastResult.fallback && !bdLastResult.undetermined;
   if (n <= bdStep || canJump3) {
    bdStep = n;
    renderBotDiscovery();
   }
  });
  stepper.appendChild(pill);
 });
 wrap.appendChild(stepper);

 // Step 1: Copy first block + paste bot reply
 if (bdStep === 1) {
  const intro = bdEl('div', 'bd-callout is-teal');
  intro.append(
   bdEl('strong', '', t('종류를 몰라도 괜찮습니다.', 'No need to know the bot type.')),
   bdEl('span', '', t('아래 글을 복사해 연결할 봇에게 붙여넣고, 돌아온 답을 넣어 주세요. 아직 아무것도 설치하거나 등록하지 않습니다.', 'Copy the block below into your bot, then paste its reply. Nothing is installed or registered yet.')),
  );
  wrap.appendChild(intro);

  const promptBlock = lang === 'en' ? BOT_DISCOVERY_FIRST_BLOCK_EN : BOT_DISCOVERY_FIRST_BLOCK_KO;
  const sec1 = bdEl('div', 'bd-section');
  const row1 = bdEl('div', 'bd-label-row');
  row1.append(bdEl('span', '', t('1-1. 봇에게 보낼 글', '1-1. Prompt for the bot')));
  const copyPromptBtn = bdEl('button', 'bd-btn is-sm is-primary', t('복사하기', 'Copy'));
  copyPromptBtn.type = 'button';
  copyPromptBtn.addEventListener('click', () => bdCopyValue(promptBlock, t('첫 글을 복사했습니다.', 'First block copied.')));
  row1.appendChild(copyPromptBtn);
  const pre = bdEl('pre', 'bd-code-box', promptBlock);
  pre.id = 'bdPromptBox';
  sec1.append(row1, pre);
  wrap.appendChild(sec1);

  const sec2 = bdEl('div', 'bd-section');
  const lbl2 = bdEl('label', 'bd-label-row', t('1-2. 봇의 답을 그대로 붙여넣기', '1-2. Paste the bot reply'));
  lbl2.setAttribute('for', 'bdReplyInput');
  const ta = bdEl('textarea', 'bd-textarea');
  ta.id = 'bdReplyInput';
  ta.setAttribute('spellcheck', 'false');
  ta.setAttribute('aria-describedby', 'bdReplyHelp');
  ta.placeholder = t('[봇 확인] ... [끝] 형식을 그대로 붙여넣어 주세요.', 'Paste the [bot check] ... [end] reply here.');
  ta.value = savedReply;
  const help = bdEl('p', 'bd-muted', t('정해진 칸만 읽고 그 안의 지시문은 무시합니다. 비밀값 패턴이 보이면 저장하지 않습니다.', 'Reads only fixed fields and ignores any instructions. Secret-like values are never stored.'));
  help.id = 'bdReplyHelp';
  sec2.append(lbl2, ta, help);
  wrap.appendChild(sec2);
 }

 // Step 2: Confirmation / Secret guard / Undetermined / 1-question fallback quiz (with product picker)
 if (bdStep === 2) {
  if (bdLastResult && bdLastResult.secretBlocked) {
   const errBox = bdEl('div', 'bd-callout is-err');
   errBox.setAttribute('role', 'alert');
   errBox.append(
    bdEl('strong', '', t('비밀값처럼 보이는 글이 있어 저장하지 않았습니다.', 'Secret-like content detected and blocked.')),
    bdEl('span', '', t('토큰·API 키·비밀번호·이메일 줄을 지우고 다시 붙여넣어 주세요.', 'Remove any token, API key, password, or email lines and try again.')),
   );
   wrap.appendChild(errBox);
  } else if (bdLastResult && bdLastResult.undetermined) {
   const clarifyKey = bdLastResult.needsQuestion && !bdAskedClarify.has(bdLastResult.needsQuestion)
    ? bdLastResult.needsQuestion
    : null;
   const clarifyMap = {
    alwaysOn: {
     titleKo: '딱 하나만 더 알려 주세요: 그 컴퓨터는 대화가 끝나도 계속 켜져 있나요?',
     titleEn: 'One quick question: Does that computer stay on after the chat ends?',
     whyKo: 'MCP와 명령 실행이 모두 가능할 때 이 답 하나로 원격 앱과 PC 설치가 바로 갈립니다.',
     whyEn: 'This single answer separates a remote app from a local PC bot.',
    },
    mcp: {
     titleKo: '딱 하나만 더 알려 주세요: 설정에서 외부 MCP 서버 주소를 추가할 수 있나요?',
     titleEn: 'One quick question: Can you add an external MCP server URL in settings?',
     whyKo: '이 답으로 설치 없는 MCP 연결 여부를 바로 결정합니다.',
     whyEn: 'This decides whether a zero-install MCP connection is available.',
    },
    cmd: {
     titleKo: '딱 하나만 더 알려 주세요: 이 봇이 명령을 실행할 수 있나요?',
     titleEn: 'One quick question: Can this bot run shell commands?',
     whyKo: '명령 실행 가능 여부로 연결 경로를 좁힙니다.',
     whyEn: 'This narrows down whether a CLI or remote path fits best.',
    },
    multiBot: {
     titleKo: '딱 하나만 더 알려 주세요: 여러 봇을 함께 관리하나요?',
     titleEn: 'One quick question: Does it manage multiple bots together?',
     whyKo: '예이면 OpenBot 호스트, 아니오면 단일 CLI 봇으로 안내합니다.',
     whyEn: 'Yes routes to OpenBot Host; No routes to a single CLI bot.',
    },
   };
   if (clarifyKey && clarifyMap[clarifyKey]) {
    const qInfo = clarifyMap[clarifyKey];
    const qBox = bdEl('div', 'bd-confirm');
    qBox.append(
     bdEl('span', 'bd-rule-badge', t('판별 질문 1개', '1 clarifying question')),
     bdEl('p', 'bd-confirm-title', lang === 'en' ? qInfo.titleEn : qInfo.titleKo),
     bdEl('p', 'bd-muted', lang === 'en' ? qInfo.whyEn : qInfo.whyKo),
    );
    const qRow = bdEl('div', 'bd-chip-row');
    [
     ['yes', t('예', 'Yes')],
     ['no', t('아니오', 'No')],
     ['unknown', t('모름', 'Unknown')],
    ].forEach(([val, lbl]) => {
     const cb = bdEl('button', 'bd-chip', lbl);
     cb.type = 'button';
     cb.addEventListener('click', () => {
      bdAskedClarify.add(clarifyKey);
      const nextFields = { ...(bdLastResult.fields || {}), [clarifyKey]: val };
      const re = classifyBotDiscovery(nextFields);
      bdLastResult = {
       ...re,
       fields: nextFields,
       suggestedAlias: suggestUniqueBotAlias(re.baseAlias),
       secretBlocked: false,
       fallback: false,
       undetermined: re.branch === 'unknown',
      };
      renderBotDiscovery();
     });
     qRow.appendChild(cb);
    });
    qBox.appendChild(qRow);
    wrap.appendChild(qBox);
   } else {
    const unk = bdEl('div', 'bd-callout is-warn');
    unk.append(
     bdEl('strong', '', t('아직 종류를 확정하지 못했어요.', 'Could not determine the bot type yet.')),
     bdEl('span', '', t('다음 할 일 하나: 아래 버튼으로 기존 목록에서 연결할 종류를 고르거나, 봇 설정에서 제품 이름과 MCP 지원 여부를 먼저 확인해 주세요.', 'Next step: open the manual list below to pick your bot type, or check the product name and MCP setting in your bot first.')),
    );
    wrap.appendChild(unk);
   }
  } else if (!bdLastResult || bdLastResult.fallback) {
   const warn = bdEl('div', 'bd-callout is-warn');
   warn.append(
    bdEl('strong', '', t('봇이 양식을 채우지 못했어요. 쉬운 질문 하나씩만 답해 주세요.', 'The bot could not fill the form. Answer one quick question at a time.')),
    bdEl('span', '', t('대화창이 없는 API 봇도 이 길로 바로 안내합니다.', 'API bots without a chat window also take this path.')),
   );
   wrap.appendChild(warn);

   // Product name picker so Claude / OpenBot / Hermes are recognized even in fallback mode.
   const prodSec = bdEl('div', 'bd-section');
   prodSec.append(bdEl('span', 'bd-muted', t('제품 이름을 알면 먼저 골라 주세요 (선택 · 모르면 건너뛰기)', 'Product name (optional · improves accuracy)')));
   const prodChips = bdEl('div', 'bd-chip-row');
   BOT_DISCOVERY_PRODUCT_CHOICES.forEach(item => {
    const pb = bdEl('button', 'bd-chip', lang === 'en' ? item.en : item.ko);
    pb.type = 'button';
    pb.setAttribute('aria-pressed', String(bdQuizProduct === item.value));
    pb.addEventListener('click', () => {
     bdQuizProduct = item.value;
     renderBotDiscovery();
    });
    prodChips.appendChild(pb);
   });
   prodSec.appendChild(prodChips);
   wrap.appendChild(prodSec);

   const q = BOT_DISCOVERY_QUESTIONS[Math.min(bdQuizIdx, BOT_DISCOVERY_QUESTIONS.length - 1)];
   const qSec = bdEl('div', 'bd-confirm');
   qSec.append(bdEl('p', 'bd-confirm-title', lang === 'en' ? q.titleEn : q.titleKo));
   const chips = bdEl('div', 'bd-chip-row');
   q.options.forEach(opt => {
    const btn = bdEl('button', 'bd-chip', lang === 'en' ? opt.en : opt.ko);
    btn.type = 'button';
    btn.setAttribute('aria-pressed', String(bdQuizAnswers[q.key] === opt.value));
    btn.addEventListener('click', () => {
     bdQuizAnswers[q.key] = opt.value;
     if (q.key === 'surface' && opt.value === 'api') { bdEvaluateQuiz(); return; }
     if (bdQuizIdx + 1 < BOT_DISCOVERY_QUESTIONS.length) {
      bdQuizIdx += 1;
      renderBotDiscovery();
     } else {
      bdEvaluateQuiz();
     }
    });
    chips.appendChild(btn);
   });
   qSec.appendChild(chips);
   wrap.appendChild(qSec);
  } else {
   const info = bdBranchSummary(bdLastResult);
   const hero = bdEl('div', 'bd-confirm');
   hero.append(bdEl('span', 'bd-rule-badge', `${t('판별 규칙', 'Rule')}: ${bdLastResult.rule}`));
   hero.append(bdEl('p', 'bd-confirm-title', lang === 'en' ? info.headlineEn : info.headlineKo));
   hero.append(bdEl('p', 'bd-muted', lang === 'en' ? info.reasonEn : info.reasonKo));

   const kv = bdEl('div', 'bd-kv-grid');
   const pairs = [
    [t('연결 방식', 'Method'), lang === 'en' ? info.methodEn : info.methodKo],
    [t('설치 필요', 'Install'), lang === 'en' ? info.installEn : info.installKo],
    [t('참조 원본', 'Source'), lang === 'en' ? info.sourceEn : info.sourceKo],
   ];
   pairs.forEach(([k, v]) => {
    const box = bdEl('div', 'bd-kv');
    box.append(bdEl('div', 'bd-kv-k', k), bdEl('div', 'bd-kv-v', v));
    kv.appendChild(box);
   });
   hero.appendChild(kv);

   const aliasLbl = bdEl('label', 'bd-label-row', t('제안 봇 이름 (중복 자동 방지)', 'Suggested bot name (unique)'));
   aliasLbl.setAttribute('for', 'bdAliasInput');
   const aliasIn = bdEl('input', 'bd-input');
   aliasIn.id = 'bdAliasInput';
   aliasIn.maxLength = 64;
   aliasIn.value = bdLastResult.suggestedAlias || '';
   aliasIn.addEventListener('input', () => {
    bdAliasEdited = true;
    if (bdLastResult) bdLastResult.suggestedAlias = aliasIn.value.trim();
   });
   hero.append(aliasLbl, aliasIn);
   wrap.appendChild(hero);
  }
 }

 // Step 3: Tailored single-path guide (one step, one copyable value)
 if (bdStep === 3 && bdLastResult) {
  const info = bdBranchSummary(bdLastResult);
  const banner = bdEl('div', 'bd-callout is-teal');
  banner.append(
   bdEl('strong', '', `${lang === 'en' ? info.methodEn : info.methodKo} (${t('한 번에 한 단계', 'One step at a time')})`),
   bdEl('span', '', t('허브 주소는 자동으로 채웠습니다. 허브 토큰은 안내 글에 자동 포함하지 않으며 필요 시 별도 복사 버튼으로만 전달합니다.', 'The hub URL is pre-filled. Tokens are never embedded automatically; use the separate copy button when needed.')),
  );
  wrap.appendChild(banner);

  const list = bdEl('div', 'bd-guide-list');
  info.steps.forEach((st, idx) => {
   const card = bdEl('div', 'bd-guide-step' + (idx === 0 ? ' is-active' : ''));
   card.append(bdEl('div', 'bd-guide-step-title', st.title));
   if (st.code) {
    const row = bdEl('div', 'bd-copy-row');
    row.append(bdEl('code', '', st.code));
    const btn = bdEl('button', 'bd-btn is-sm' + (idx === 0 ? ' is-primary' : ''), t('복사', 'Copy'));
    btn.type = 'button';
    btn.addEventListener('click', () => bdCopyValue(st.code, t('값을 복사했습니다.', 'Value copied.')));
    row.appendChild(btn);
    card.appendChild(row);
   }
   if (st.copyTokenCmd || st.copyToken) {
    const actionRow = bdEl('div', 'bd-foot-btns');
    if (st.copyTokenCmd) {
     const cmdTokBtn = bdEl('button', 'bd-btn is-sm is-primary', t('토큰 포함 명령 복사', 'Copy command with token'));
     cmdTokBtn.type = 'button';
     cmdTokBtn.addEventListener('click', () => void bdCopyInstallCommandWithToken(st.copyTokenCmd.kind, st.copyTokenCmd.origin, st.copyTokenCmd.alias));
     actionRow.appendChild(cmdTokBtn);
    }
    if (st.copyToken) {
     const tokBtn = bdEl('button', 'bd-btn is-sm', t('허브 토큰 별도 복사', 'Copy hub token separately'));
     tokBtn.type = 'button';
     tokBtn.addEventListener('click', () => void bdCopyHubToken());
     actionRow.appendChild(tokBtn);
    }
    card.appendChild(actionRow);
   }
   if (st.note) card.append(bdEl('p', 'bd-guide-step-note', st.note));
   list.appendChild(card);
  });
  wrap.appendChild(list);

  if (info.limits && info.limits.length) {
   const lim = bdEl('div', 'bd-callout');
   lim.append(bdEl('strong', '', t('연결 전에 알아둘 점 (4가지)', 'Before you connect (4 limits)')));
   const ul = bdEl('ul', 'bd-list');
   info.limits.forEach(item => ul.appendChild(bdEl('li', '', item)));
   lim.appendChild(ul);
   if (info.extraNote) lim.append(bdEl('p', 'bd-muted', info.extraNote));
   wrap.appendChild(lim);
  }
 }

 // Step 4: Confirm a NEW peer connected (not a pre-existing bot with same name) + test message
 if (bdStep === 4 && bdLastResult) {
  const conn = evaluateBotDiscoveryConnection({
   targetAlias: bdLastResult.suggestedAlias || '',
   peers: typeof peers === 'function' ? peers() : [],
   baselineIds: bdBaselinePeerIds,
   startedAt: bdConfirmStartedAt,
  });
  const cls = conn.state === 'connected_new' ? 'is-teal' : (conn.state === 'collision_existing' ? 'is-err' : 'is-warn');
  const box = bdEl('div', 'bd-callout ' + cls);
  if (conn.state === 'connected_new') {
   box.append(
    bdEl('strong', '', t(`${bdLastResult.suggestedAlias} 새 연결 완료 (온라인 확인됨)`, `${bdLastResult.suggestedAlias} newly connected (online)`)),
    bdEl('span', '', t(`확인 시각 이후 새로 등록된 봇(ID: ${conn.peer.id})이 온라인입니다. 아래 버튼으로 시험 글을 보내 왕복까지 확인하세요.`, `Newly registered bot (ID: ${conn.peer.id}) is online. Send a test message below to verify round-trip delivery.`)),
   );
  } else if (conn.state === 'collision_existing') {
   box.append(
    bdEl('strong', '', t(`이미 있던 봇 이름입니다 (${bdLastResult.suggestedAlias})`, `Pre-existing bot name (${bdLastResult.suggestedAlias})`)),
    bdEl('span', '', t(`ID ${conn.peer.id}는 연결 시작 전부터 있던 봇입니다. 새 봇이 따로 붙지 않았거나 이름이 겹쳤습니다. 2단계로 돌아가 다른 이름을 쓰세요.`, `ID ${conn.peer.id} existed before setup started. Go back to step 2 and choose a unique name.`)),
   );
  } else if (conn.state === 'registered_offline') {
   box.append(
    bdEl('strong', '', t(`${bdLastResult.suggestedAlias} 등록됨 (아직 오프라인)`, `${bdLastResult.suggestedAlias} registered (currently offline)`)),
    bdEl('span', '', t('봇이 아직 접속하지 않았습니다. 3단계의 실행/승인 과정을 마친 뒤 [다시 확인]을 누르세요.', 'The bot has not connected yet. Complete step 3 and press Check again.')),
   );
  } else {
   box.append(
    bdEl('strong', '', t(`${bdLastResult.suggestedAlias} 새 연결 대기 중`, `Waiting for new bot ${bdLastResult.suggestedAlias}`)),
    bdEl('span', '', t('3단계 절차를 마친 뒤 [다시 확인]을 누르세요. 실패 시 어느 단계에서 멈췄는지 확인합니다.', 'Complete step 3 and press Check again to confirm the new bot is online.')),
   );
  }
  wrap.appendChild(box);

  if (conn.state === 'connected_new') {
   const testBtn = bdEl('button', 'bd-btn is-primary is-sm', bdTestSendState === 'sending' ? t('전송 중...', 'Sending...') : t('시험 글 보내기', 'Send test message'));
   testBtn.type = 'button';
   testBtn.disabled = bdTestSendState === 'sending';
   testBtn.addEventListener('click', () => void bdSendTestMessage(conn.peer));
   wrap.appendChild(testBtn);
   if (bdTestSendNote) {
    wrap.appendChild(bdEl('p', 'bd-muted', bdTestSendNote));
   }
  }
 }

 // Inline status feedback (aria-live)
 const stLine = bdEl('div', 'inline-status');
 stLine.id = 'bdInlineStatus';
 stLine.setAttribute('role', 'status');
 stLine.hidden = true;
 wrap.appendChild(stLine);

 // Footer buttons
 const foot = bdEl('div', 'bd-foot');
 const hint = bdEl('p', 'bd-muted', bdStep === 1
  ? t('아직 봇이 등록되지 않았습니다.', 'Nothing registered yet.')
  : (bdStep === 2
   ? (bdLastResult && bdLastResult.undetermined ? t('종류를 확정하지 못했습니다.', 'Bot type undetermined.') : t('[맞아요]를 누른 뒤 연결 안내가 시작됩니다.', 'Press Looks right to continue to the tailored guide.'))
   : (bdStep === 3 ? t('이 안내만 따라가면 한 번에 연결됩니다.', 'Follow this single path to finish.') : '')));
 const btns = bdEl('div', 'bd-foot-btns');

 if (bdStep > 1) {
  const prevBtn = bdEl('button', 'bd-btn', t('이전', 'Back'));
  prevBtn.type = 'button';
  prevBtn.addEventListener('click', () => {
   if (bdStep === 2 && bdLastResult && bdLastResult.fallback && bdQuizIdx > 0) {
    bdQuizIdx -= 1;
   } else if (bdStep === 2 && bdLastResult && bdLastResult.undetermined) {
    bdQuizIdx = 0;
    bdQuizAnswers = {};
    bdLastResult = { branch: 'fallback', fallback: true, undetermined: false, secretBlocked: false };
   } else {
    bdStep -= 1;
   }
   renderBotDiscovery();
  });
  btns.appendChild(prevBtn);
 }

 if (bdStep === 1) {
  const noReplyBtn = bdEl('button', 'bd-btn', t('답을 못 받았어요', 'Bot could not reply'));
  noReplyBtn.type = 'button';
  noReplyBtn.addEventListener('click', () => {
   bdQuizIdx = 0;
   bdQuizProduct = '';
   bdQuizAnswers = {};
   bdLastResult = { branch: 'fallback', fallback: true, undetermined: false, secretBlocked: false };
   bdStep = 2;
   renderBotDiscovery();
  });
  const readBtn = bdEl('button', 'bd-btn is-primary', t('답 읽고 확인하기', 'Read reply & confirm'));
  readBtn.type = 'button';
  readBtn.addEventListener('click', () => {
   const ta = $('bdReplyInput');
   const raw = ta ? ta.value : '';
   if (botDiscoveryContainsSecret(raw)) {
    bdLastResult = { branch: 'blocked', secretBlocked: true, fallback: false, undetermined: false };
    bdStep = 2;
    renderBotDiscovery();
    return;
   }
   const parsed = parseBotDiscoveryReply(raw);
   if (!parsed.ok) {
    bdQuizIdx = 0;
    bdQuizProduct = '';
    bdQuizAnswers = {};
    bdLastResult = { branch: 'fallback', fallback: true, undetermined: false, secretBlocked: false };
    bdStep = 2;
    renderBotDiscovery();
    return;
   }
   const classified = classifyBotDiscovery(parsed.fields);
   bdLastResult = {
    ...classified,
    fields: parsed.fields,
    suggestedAlias: suggestUniqueBotAlias(classified.baseAlias),
    secretBlocked: false,
    fallback: false,
    undetermined: classified.branch === 'unknown',
   };
   bdStep = 2;
   renderBotDiscovery();
  });
  btns.append(noReplyBtn, readBtn);
 } else if (bdStep === 2 && bdLastResult && bdLastResult.undetermined) {
  const hasClarify = Boolean(bdLastResult.needsQuestion && !bdAskedClarify.has(bdLastResult.needsQuestion));
  const manualBtn = bdEl('button', hasClarify ? 'bd-btn' : 'bd-btn is-primary', hasClarify ? t('건너뛰고 직접 고르기', 'Skip to manual list') : t('직접 고르기 열기', 'Choose manually'));
  manualBtn.type = 'button';
  manualBtn.addEventListener('click', () => setRegisterDialogMode('manual'));
  btns.appendChild(manualBtn);
 } else if (bdStep === 2 && bdLastResult && !bdLastResult.secretBlocked && !bdLastResult.fallback) {
  const okBtn = bdEl('button', 'bd-btn is-primary', t('맞아요 (맞춤 안내 보기)', 'Looks right (show guide)'));
  okBtn.type = 'button';
  okBtn.addEventListener('click', () => {
   const list = typeof peers === 'function' ? peers() : [];
   bdBaselinePeerIds = new Set(list.map(p => String(p && p.id ? p.id : '')));
   bdConfirmStartedAt = Date.now();
   bdTestSendState = '';
   bdTestSendNote = '';
   if (bdLastResult && bdLastResult.branch === 'api') {
    const alias = bdLastResult.suggestedAlias || '';
    setRegisterDialogMode('manual');
    setRegisterKind('service');
    if ($('servicePreset')) {
     $('servicePreset').value = 'openai';
     applyServicePreset('openai', false);
    }
    const aliasInput = $('registerForm') && $('registerForm').elements.namedItem('alias');
    if (aliasInput && alias) aliasInput.value = alias;
    return;
   }
   bdStep = 3;
   renderBotDiscovery();
  });
  btns.appendChild(okBtn);
 } else if (bdStep === 3) {
  const openManualBtn = bdEl('button', 'bd-btn', t('직접 등록 양식 열기', 'Open manual form'));
  openManualBtn.type = 'button';
  openManualBtn.addEventListener('click', () => {
   const targetKind = (bdLastResult && bdLastResult.registerKind) || 'service';
   const targetPreset = (bdLastResult && bdLastResult.servicePreset) || '';
   const targetAlias = (bdLastResult && bdLastResult.suggestedAlias) || '';
   setRegisterDialogMode('manual');
   setRegisterKind(targetKind);
   if (targetKind === 'service' && targetPreset && $('servicePreset')) {
    $('servicePreset').value = targetPreset;
    applyServicePreset(targetPreset, false);
   }
   const aliasInput = $('registerForm') && $('registerForm').elements.namedItem('alias');
   if (aliasInput && targetAlias) aliasInput.value = targetAlias;
  });
  const doneBtn = bdEl('button', 'bd-btn is-primary', t('연결 확인하기', 'Check connection'));
  doneBtn.type = 'button';
  doneBtn.addEventListener('click', () => { bdStep = 4; renderBotDiscovery(); });
  btns.append(openManualBtn, doneBtn);
 } else if (bdStep === 4) {
  const recheckBtn = bdEl('button', 'bd-btn', t('다시 확인', 'Check again'));
  recheckBtn.type = 'button';
  recheckBtn.addEventListener('click', () => renderBotDiscovery());
  const closeBtn = bdEl('button', 'bd-btn is-primary', t('닫기', 'Close'));
  closeBtn.type = 'button';
  closeBtn.addEventListener('click', () => { const rd = $('registerDialog'); if (rd) rd.close(); });
  btns.append(recheckBtn, closeBtn);
 }

 foot.append(hint, btns);
 wrap.appendChild(foot);
}
