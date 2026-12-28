// --- Task #258: Guided bot discovery (ask the bot first, show one tailored path) ---
// Pure DOM construction only (textContent + createElement); no embedded tokens.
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
 '여러 봇을 함께 관리하나: 예 / 아니오 / 모름',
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
 'Do you manage multiple bots together: yes / no / unknown',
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
   Object.freeze({ value: 'multi', ko: '여러 봇 함께 관리', en: 'Manages multiple bots' }),
   Object.freeze({ value: 'scheduled', ko: '자동 주기 실행', en: 'Runs on a schedule' }),
   Object.freeze({ value: 'secret', ko: '비밀값 외부 안전 저장', en: 'Stores secrets safely' }),
   Object.freeze({ value: 'none', ko: '모름 / 해당 없음', en: 'Unknown / none' }),
  ]),
 }),
]);

let bdMode = 'discover';
let bdStep = 1;
let bdQuizIdx = 0;
let bdQuizAnswers = {};
let bdLastResult = null;
let bdAliasEdited = false;

function botDiscoveryContainsSecret(raw) {
 const s = String(raw || '');
 if (!s) return false;
 return /(?:sk-[a-z0-9_-]{8,}|xai-[a-z0-9_-]{8,}|ghp_[a-z0-9]{10,}|glpat-[a-z0-9_-]{10,}|AKIA[0-9A-Z]{12,}|bearer\s+\S{10,}|(?:api[_-]?key|password|secret|token|비밀번호|토큰)\s*[:=]\s*["']?(?!(?:모름|unknown|예|아니오|yes|no|true|false)(?:\s|$))[^\s"']{6,}|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})/i.test(s);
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
 if (s.includes('api') || s.includes('대화창 없음') || s.includes('no chat')) return 'api';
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
  else if (k.includes('여러 봇') || k.includes('multiple bots')) { out.multiBot = bdNormBool(v); matched += 1; }
 }
 if (matched < 2) return { ok: false, reason: 'too_few_fields', fields: out };
 return { ok: true, reason: '', fields: out };
}

function classifyBotDiscovery(fields) {
 if (!fields) return { branch: 'fallback', rule: 'no_fields', baseAlias: 'my-bot', registerKind: 'service', servicePreset: 'web' };
 const prod = String(fields.product || '').toLowerCase();
 const surface = fields.surface || 'unknown';
 const mcp = fields.mcp || 'unknown';
 const cmd = fields.cmd || 'unknown';
 const alwaysOn = fields.alwaysOn || 'unknown';
 const secretStore = fields.secretStore || 'unknown';
 const scheduled = fields.scheduled || 'unknown';
 const multiBot = fields.multiBot || 'unknown';

 if (surface === 'api') {
  return { branch: 'api', rule: 'Q1=api', baseAlias: 'api-bot', registerKind: 'service', servicePreset: 'openai' };
 }
 if (prod.includes('openbot') || (alwaysOn === 'yes' && multiBot === 'yes')) {
  return { branch: 'openbot', rule: 'Q4=yes,Q5=multi', baseAlias: 'openbot-host', registerKind: 'openbot', servicePreset: '' };
 }
 if (prod.includes('hermes')) {
  return { branch: 'cli', rule: 'product=hermes', baseAlias: 'hermes-bot', registerKind: 'hermes', servicePreset: '' };
 }
 // Known AI app or MCP app on ephemeral sandbox (Q4=no prevents PC misrouting).
 if (prod.includes('claude') && surface !== 'terminal' && alwaysOn !== 'yes') {
  return { branch: 'claude', rule: 'product=claude,Q4!=yes', baseAlias: '듀엣', registerKind: 'service', servicePreset: 'mcp' };
 }
 if (mcp === 'yes' && alwaysOn === 'no') {
  return prod.includes('claude')
   ? { branch: 'claude', rule: 'Q2=yes,Q4=no', baseAlias: '듀엣', registerKind: 'service', servicePreset: 'mcp' }
   : { branch: 'mcp', rule: 'Q2=yes,Q4=no', baseAlias: 'mcp-bot', registerKind: 'service', servicePreset: 'mcp' };
 }
 if (surface === 'terminal' || (cmd === 'yes' && alwaysOn === 'yes')) {
  return { branch: 'cli', rule: 'Q1=terminal|Q3=yes,Q4=yes', baseAlias: 'cli-bot', registerKind: 'peer', servicePreset: '' };
 }
 if (mcp === 'yes' && cmd !== 'yes') {
  return { branch: 'mcp', rule: 'Q2=yes,Q3!=yes', baseAlias: 'mcp-bot', registerKind: 'service', servicePreset: 'mcp' };
 }
 if (secretStore === 'yes' || scheduled === 'yes' || prod.includes('muse') || prod.includes('grok')) {
  const preset = prod.includes('muse') ? 'muse' : (prod.includes('grok') ? 'grokbot' : 'web');
  return { branch: 'rest', rule: 'Q5=secret|scheduled', baseAlias: preset === 'muse' ? '뮤즈' : (preset === 'grokbot' ? '그록봇' : 'cloud-bot'), registerKind: 'service', servicePreset: preset };
 }
 return { branch: 'fallback', rule: 'ambiguous', baseAlias: 'my-bot', registerKind: 'service', servicePreset: 'web' };
}

function suggestUniqueBotAlias(baseAlias) {
 const raw = String(baseAlias || 'bot').trim() || 'bot';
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

function bdHubOrigin() {
 try { return String(window.location && window.location.origin ? window.location.origin : '').replace(/\/+$/, ''); }
 catch { return 'https://<your-hub>'; }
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

function bdBranchSummary(res) {
 const origin = bdHubOrigin() || 'https://<your-hub>';
 const alias = (res && res.suggestedAlias) || 'my-bot';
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
    code: i === 2 ? `${origin}/mcp` : (i === 5 ? (lang === 'en' ? 'List connected bots' : '연결된 봇 목록 보여줘') : ''),
    note: i === 2 ? t('이 칸에는 주소만 넣습니다. 허브 토큰은 넣지 않습니다.', 'Paste only the URL here. Never paste a hub token here.') : '',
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
   installKo: 'PC 명령 1회',
   installEn: '1 PC command',
   sourceKo: '호스트 자동 등록',
   sourceEn: 'Host auto-discovery',
   steps: [
    { title: t('1. 해당 PC 터미널에서 호스트 연결 명령 실행', '1. Run the host connect command on that PC'), code: `peers connect --host --hub ${origin}`, note: t('OpenBot 주소와 설치된 도구는 실행 명령이 자동으로 수집합니다.', 'The CLI collects the OpenBot URL and installed tools automatically.') },
    { title: t('2. 허브가 하위 봇을 읽어오면 다음 단계에서 온라인 확인', '2. Verify discovered bots online in the next step'), code: '', note: '' },
   ],
   limits: [],
   extraNote: '',
  },
  cli: {
   headlineKo: `터미널 코딩 봇이에요. 명령 1줄만 실행하면 연결되고 재시작해도 이어져요.`,
   headlineEn: `This is a headless CLI bot. Run one line to connect and keep the same ID across restarts.`,
   reasonKo: '상시 켜진 터미널/서버 환경의 단일 봇으로 Go peers CLI 연결이 가장 안정적입니다.',
   reasonEn: 'Always-on terminal environment: Go peers CLI provides persistent reconnects.',
   methodKo: 'CLI 헤드리스 (peers connect)',
   methodEn: 'CLI headless (peers connect)',
   installKo: 'CLI 명령 1회',
   installEn: '1 CLI command',
   sourceKo: 'v0.8.85 이어받기 지원',
   sourceEn: 'v0.8.85 resume key',
   steps: [
    { title: t('1. 작업 폴더 터미널에서 아래 명령 실행', '1. Run this line inside your project terminal'), code: `peers connect --name ${alias} --hub ${origin}`, note: t('봇 전용 토큰과 이어받기 키가 자동으로 준비됩니다.', 'A dedicated peer token and resume key are prepared automatically.') },
    { title: t('2. 연결 확인 단계에서 온라인 상태 확인', '2. Check online status in the final step'), code: '', note: '' },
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
   headlineKo: `클라우드 REST 폴링 봇이에요. 설치 없이 허브 가이드로 바로 연동해요.`,
   headlineEn: `This is a cloud REST polling bot. Connect directly using the hub guide.`,
   reasonKo: '주기 실행 또는 외부 비밀 저장이 가능해 HTTP REST + 5분 폴링 경로를 권장합니다.',
   reasonEn: 'Supports scheduling or secret storage; HTTP REST + 5-min polling is recommended.',
   methodKo: 'HTTP REST + 폴링',
   methodEn: 'HTTP REST + polling',
   installKo: '설치 없음',
   installEn: 'None',
   sourceKo: '/guide?format=md',
   sourceEn: '/guide?format=md',
   steps: [
    { title: t('1. 봇에게 REST 체크리스트 및 curl 5종 가이드 열기', '1. Give the bot the REST checklist & 5 curl examples'), code: `${origin}/guide?format=md`, note: t('커스텀 User-Agent와 정확한 id / from_id 필드를 안내합니다.', 'Covers custom User-Agent and exact id / from_id fields.') },
    { title: t('2. 연결 확인 단계에서 온라인 여부 점검', '2. Check online status in the final step'), code: '', note: '' },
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
 };
 return map[res && res.branch] || map.claude;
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
 bdQuizAnswers = {};
 bdLastResult = null;
 bdAliasEdited = false;
}

function bdEvaluateQuiz() {
 const fields = {
  product: '',
  surface: bdQuizAnswers.surface || 'unknown',
  mcp: bdQuizAnswers.mcp || 'unknown',
  cmd: bdQuizAnswers.cmd || 'unknown',
  alwaysOn: bdQuizAnswers.alwaysOn || 'unknown',
  multiBot: bdQuizAnswers.extras === 'multi' ? 'yes' : 'no',
  scheduled: bdQuizAnswers.extras === 'scheduled' ? 'yes' : 'no',
  secretStore: bdQuizAnswers.extras === 'secret' ? 'yes' : 'no',
 };
 const classified = classifyBotDiscovery(fields);
 bdLastResult = {
  ...classified,
  fields,
  suggestedAlias: suggestUniqueBotAlias(classified.baseAlias),
  secretBlocked: false,
  fallback: classified.branch === 'fallback',
 };
 if (bdLastResult.branch === 'fallback') {
  bdLastResult.branch = 'rest';
  bdLastResult.fallback = false;
 }
 bdStep = 2;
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
   if (n <= bdStep || (n === 3 && bdLastResult && !bdLastResult.secretBlocked && !bdLastResult.fallback)) {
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

 // Step 2: Confirmation / Secret guard / 1-question fallback quiz
 if (bdStep === 2) {
  if (bdLastResult && bdLastResult.secretBlocked) {
   const errBox = bdEl('div', 'bd-callout is-err');
   errBox.setAttribute('role', 'alert');
   errBox.append(
    bdEl('strong', '', t('비밀값처럼 보이는 글이 있어 저장하지 않았습니다.', 'Secret-like content detected and blocked.')),
    bdEl('span', '', t('토큰·API 키·비밀번호·이메일 줄을 지우고 다시 붙여넣어 주세요.', 'Remove any token, API key, password, or email lines and try again.')),
   );
   wrap.appendChild(errBox);
  } else if (!bdLastResult || bdLastResult.fallback) {
   const warn = bdEl('div', 'bd-callout is-warn');
   warn.append(
    bdEl('strong', '', t('봇이 양식을 채우지 못했어요. 쉬운 질문 하나씩만 답해 주세요.', 'The bot could not fill the form. Answer one quick question at a time.')),
    bdEl('span', '', t('대화창이 없는 API 봇도 이 길로 바로 안내합니다.', 'API bots without a chat window also take this path.')),
   );
   wrap.appendChild(warn);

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
   bdEl('span', '', t('허브 주소는 자동으로 채웠습니다. 여기서는 허브 토큰을 넣지 않습니다.', 'The hub URL is pre-filled. Never embed a hub token in pasted prompts.')),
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

 // Step 4: Completion check against live peers()
 if (bdStep === 4 && bdLastResult) {
  const targetAlias = (bdLastResult.suggestedAlias || '').trim().toLowerCase();
  const matchedPeer = (typeof peers === 'function' ? peers() : []).find(
   p => String(p && p.alias ? p.alias : '').trim().toLowerCase() === targetAlias
  );
  const online = Boolean(matchedPeer && matchedPeer.status === 'online');
  const box = bdEl('div', 'bd-callout ' + (online ? 'is-teal' : 'is-warn'));
  box.append(
   bdEl('strong', '', online
    ? t(`${bdLastResult.suggestedAlias} 연결 완료 (온라인 확인됨)`, `${bdLastResult.suggestedAlias} connected (online)`)
    : t(`${bdLastResult.suggestedAlias} 연결 대기 중`, `Waiting for ${bdLastResult.suggestedAlias} to connect`)),
   bdEl('span', '', online
    ? t('봇 목록에서 온라인 상태를 확인했습니다. 이제 대화방에서 바로 말을 걸 수 있습니다.', 'Confirmed online in the hub. You can message it right away.')
    : t('3단계 절차를 마친 뒤 [다시 확인]을 누르세요. 실패 시 어느 단계에서 멈췄는지 확인합니다.', 'Complete step 3 and press Check again to confirm online status.')),
  );
  wrap.appendChild(box);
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
   ? t('[맞아요]를 누른 뒤 연결 안내가 시작됩니다.', 'Press Looks right to continue to the tailored guide.')
   : (bdStep === 3 ? t('이 안내만 따라가면 한 번에 연결됩니다.', 'Follow this single path to finish.') : '')));
 const btns = bdEl('div', 'bd-foot-btns');

 if (bdStep > 1) {
  const prevBtn = bdEl('button', 'bd-btn', t('이전', 'Back'));
  prevBtn.type = 'button';
  prevBtn.addEventListener('click', () => {
   if (bdStep === 2 && bdLastResult && bdLastResult.fallback && bdQuizIdx > 0) {
    bdQuizIdx -= 1;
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
   bdQuizAnswers = {};
   bdLastResult = { branch: 'fallback', fallback: true, secretBlocked: false };
   bdStep = 2;
   renderBotDiscovery();
  });
  const readBtn = bdEl('button', 'bd-btn is-primary', t('답 읽고 확인하기', 'Read reply & confirm'));
  readBtn.type = 'button';
  readBtn.addEventListener('click', () => {
   const ta = $('bdReplyInput');
   const raw = ta ? ta.value : '';
   if (botDiscoveryContainsSecret(raw)) {
    bdLastResult = { branch: 'blocked', secretBlocked: true, fallback: false };
    bdStep = 2;
    renderBotDiscovery();
    return;
   }
   const parsed = parseBotDiscoveryReply(raw);
   if (!parsed.ok) {
    bdQuizIdx = 0;
    bdQuizAnswers = {};
    bdLastResult = { branch: 'fallback', fallback: true, secretBlocked: false };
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
    fallback: classified.branch === 'fallback',
   };
   bdStep = 2;
   renderBotDiscovery();
  });
  btns.append(noReplyBtn, readBtn);
 } else if (bdStep === 2 && bdLastResult && !bdLastResult.secretBlocked && !bdLastResult.fallback) {
  const okBtn = bdEl('button', 'bd-btn is-primary', t('맞아요 (맞춤 안내 보기)', 'Looks right (show guide)'));
  okBtn.type = 'button';
  okBtn.addEventListener('click', () => {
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
