// Ask the bot first: one text the person pastes to any bot, and the one setup
// path its reply points to. Read only and pure: nothing is registered, stored
// or logged here, and no token is ever part of an answer.
//
// The web dialog (web/dashboard/js/19-bot-discovery.js) classifies in the
// browser with the same rules; tests/test_bot_discovery_api.py compares both
// over every combination of answers, so change them together. HubBot and the
// phone app have no rules of their own: they ask `discoverBot`.

export type DiscoveryLang = "ko" | "en";
type Tri = "yes" | "no" | "unknown";
type Surface = "mobile" | "web" | "desktop" | "terminal" | "api" | "unknown";

export type DiscoveryFields = {
  product: string;
  surface: Surface;
  mcp: Tri;
  cmd: Tri;
  alwaysOn: Tri;
  secretStore: Tri;
  scheduled: Tri;
  multiBot: Tri;
};

export type DiscoveryBranch =
  | "claude" | "mcp" | "openbot" | "hermes" | "cli" | "rest" | "pickle" | "muse" | "api" | "unknown";

type Classified = {
  branch: DiscoveryBranch;
  rule: string;
  baseAlias: string;
  servicePreset: string;
  needsQuestion: QuestionKey | null;
};

type QuestionKey = "alwaysOn" | "mcp" | "cmd" | "multiBot" | "scheduled";

/** How the person finishes: in the other app, in a terminal, or with the text a registered bot gets. */
export type DiscoveryAction = "connect_in_app" | "run_command" | "register" | "enter_api_key";

export type DiscoveryStep = { title: string; code: string; note: string };

export type DiscoveryGuide = {
  branch: DiscoveryBranch;
  rule: string;
  headline: string;
  reason: string;
  method: string;
  alias: string;
  action: DiscoveryAction;
  /** `peers connect` flavour for action run_command. */
  command: "openbot" | "hermes" | "cli" | "";
  /**
   * What the command carries. one_time_code: register the bot, then take
   * `connect_command` from `POST /api/peers/:id/pairing`. hub_token: a host that
   * registers its own bots still needs the operator's token, so the client must
   * say that it is for the person's own computer only.
   */
  credential: "one_time_code" | "hub_token" | "";
  /** Fields for `POST /api/peers` for action register. Never holds a secret. */
  register: { adapter: "mcp"; provider: string; role: string } | null;
  steps: DiscoveryStep[];
  /** The step a client puts its own button on (register, or copy the command), or -1. */
  action_step: number;
  limits: string[];
};

export type DiscoveryQuestion = {
  key: string;
  title: string;
  why: string;
  options: { value: string; label: string }[];
};

export type DiscoveryResult = {
  ok: true;
  /** ask: nothing given yet. secret: refused, nothing read. unreadable: no form in the reply. */
  state: "ask" | "secret" | "unreadable" | "question" | "guide" | "unknown";
  /** One plain sentence for the person. */
  message: string;
  /** The text to paste to the bot, for ask and unreadable. */
  first_text: string;
  products: { value: string; label: string }[];
  questions: DiscoveryQuestion[];
  /** What was understood, without the product name: that is free text from the bot. */
  fields: Omit<DiscoveryFields, "product"> | null;
  guide: DiscoveryGuide | null;
};

const FIRST_TEXT_KO = [
  "Openhubbot이 너를 어떻게 연결할지 알아보려고 해. 아직 아무것도 설치하거나 실행하지 마. 아래 칸을 채워서 답해 줘. 모르면 '모름'이라고 쓰고, 추측하지 마. 비밀번호, 토큰, API 키, 이메일, 집·회사 주소는 쓰지 마.",
  "[봇 확인]",
  "제품 이름:",
  "사용자가 너에게 말을 거는 곳: 휴대폰 앱 / 웹사이트 / 컴퓨터 앱 / 터미널",
  "사용자가 설정에서 외부 MCP 서버 주소를 추가할 수 있나: 예 / 아니오 / 모름",
  "명령을 실행할 수 있나: 예 / 아니오 / 모름",
  "그 컴퓨터는 대화가 끝나도 계속 켜져 있나: 예 / 아니오 / 모름",
  "비밀값을 대화 밖에 안전하게 저장할 수 있나: 예 / 아니오 / 모름",
  "정해진 시간에 스스로 실행할 수 있나, 가장 짧은 간격은:",
  "이 컴퓨터에서 봇 여러 개를 직접 만들어 돌리나: 예 / 아니오 / 모름",
  "[끝]",
].join("\n");

const FIRST_TEXT_EN = [
  'Openhubbot wants to figure out how to connect you. Do not install or run anything yet. Fill in the fields below. Write "unknown" if you are not sure, and never guess. Do not include passwords, tokens, API keys, emails, or personal addresses.',
  "[bot check]",
  "Product name:",
  "Where the user talks to you: mobile app / website / desktop app / terminal",
  "Can the user add an external MCP server URL in settings: yes / no / unknown",
  "Can you run shell commands: yes / no / unknown",
  "Does that computer stay on after the chat ends: yes / no / unknown",
  "Can you store secrets safely outside chat: yes / no / unknown",
  "Can you run on a schedule, and what is the shortest interval:",
  "Do you create and run multiple bots on this computer: yes / no / unknown",
  "[end]",
].join("\n");

export function botDiscoveryFirstText(lang: DiscoveryLang): string {
  return lang === "en" ? FIRST_TEXT_EN : FIRST_TEXT_KO;
}

const PRODUCTS: readonly [value: string, ko: string, en: string][] = [
  ["Claude", "Claude 앱", "Claude app"],
  ["OpenBot", "OpenBot", "OpenBot"],
  ["Hermes", "Hermes", "Hermes"],
  ["Claude Code", "Claude Code · 코딩 CLI", "Claude Code / coding CLI"],
  ["Muse", "Muse", "Muse"],
  ["GrokBot", "GrokBot", "GrokBot"],
  ["Pickle", "피클 · 부이", "Pickle / Bui"],
  ["", "모름 / 기타", "Unknown / other"],
];

const SECRET_LIKE =
  /(?:sk-[a-z0-9_-]{8,}|xai-[a-z0-9_-]{8,}|ohb_pt_[a-z0-9_-]{10,}|gh[opsur]_[a-z0-9]{10,}|github_pat_[a-z0-9_]{10,}|xox[a-z]-[a-z0-9-]{10,}|AIza[a-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY|glpat-[a-z0-9_-]{10,}|AKIA[0-9A-Z]{12,}|bearer\s+\S{10,}|(?:api[_-]?key|password|secret|token|비밀번호|토큰)\s*[:=]\s*["']?(?!(?:모름|unknown|예|아니오|yes|no|true|false)(?:\s|$))[^\s"']{6,}|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})/i;

export function looksSecret(raw: string): boolean {
  return SECRET_LIKE.test(raw);
}

function readTri(raw: string): Tri {
  const s = raw.trim().toLowerCase();
  if (!s || s === "모름" || s === "unknown" || s === "n/a") return "unknown";
  if (/^(?:예|네|yes|true|가능|지원)/.test(s)) return "yes";
  if (/^(?:아니오|아니요|no|false|불가|미지원|없음)/.test(s)) return "no";
  if (/\d+\s*(?:초|분|시간|s|m|h|sec|min|hour)/i.test(s)) return "yes";
  return "unknown";
}

function readSurface(raw: string): Surface {
  const s = raw.trim().toLowerCase();
  if (!s) return "unknown";
  if (s.includes("대화창 없음") || s.includes("no chat") || /^api(?:\b|[\s/:,(]|$)/.test(s)) return "api";
  if (s.includes("터미널") || s.includes("terminal") || s.includes("cli")) return "terminal";
  if (s.includes("휴대폰") || s.includes("모바일") || s.includes("mobile")) return "mobile";
  if (s.includes("컴퓨터") || s.includes("데스크톱") || s.includes("desktop")) return "desktop";
  if (s.includes("웹") || s.includes("web")) return "web";
  return "unknown";
}

function noFields(): DiscoveryFields {
  return {
    product: "", surface: "unknown", mcp: "unknown", cmd: "unknown", alwaysOn: "unknown",
    secretStore: "unknown", scheduled: "unknown", multiBot: "unknown",
  };
}

/** Reads only the known lines between [봇 확인] and [끝]; everything else in the reply is ignored. */
export function parseBotReply(raw: string): DiscoveryFields | null {
  const block = /\[(?:봇 확인|bot check)\]([\s\S]*?)\[(?:끝|end)\]/i.exec(raw);
  if (!block) return null;
  const out = noFields();
  let matched = 0;
  for (const rawLine of block[1].split(/\r?\n/)) {
    const line = rawLine.trim();
    const idx = line.indexOf(":");
    if (idx <= 0) continue;
    const k = line.slice(0, idx).trim().toLowerCase();
    const v = line.slice(idx + 1).trim().slice(0, 120);
    if (!v) continue;
    if (k.includes("제품 이름") || k === "product name") out.product = v;
    else if (k.includes("말을 거는 곳") || k.includes("where the user talks")) out.surface = readSurface(v);
    else if (k.includes("외부 mcp") || k.includes("external mcp")) out.mcp = readTri(v);
    else if (k.includes("명령을 실행") || k.includes("shell commands")) out.cmd = readTri(v);
    else if (k.includes("계속 켜져") || k.includes("stay on")) out.alwaysOn = readTri(v);
    else if (k.includes("비밀값") || k.includes("secrets safely")) out.secretStore = readTri(v);
    else if (k.includes("정해진 시간") || k.includes("schedule")) out.scheduled = readTri(v);
    else if (k.includes("여러 봇") || k.includes("봇 여러 개") || k.includes("multiple bots")) out.multiBot = readTri(v);
    else continue;
    matched += 1;
  }
  return matched < 2 ? null : out;
}

export function classifyBot(f: DiscoveryFields): Classified {
  const prod = f.product.toLowerCase();
  const found = (branch: DiscoveryBranch, rule: string, baseAlias: string, servicePreset = ""): Classified =>
    ({ branch, rule, baseAlias, servicePreset, needsQuestion: null });

  if (f.surface === "api") return found("api", "Q1=api", "API-Bot", "openai");
  // A known product name decides before what the bot says it can do.
  if (prod.includes("hermes")) return found("hermes", "product=hermes", "Hermes");
  if (prod.includes("openbot")) return found("openbot", "product=openbot", "OpenBot-Host");
  if (prod.includes("claude code")) return found("cli", "product=claude-code", "Coding-CLI-Bot");
  if (prod.includes("claude") && f.surface !== "terminal" && f.alwaysOn !== "yes") {
    return found("claude", "product=claude,Q4!=yes", "Claude", "mcp");
  }
  if (prod.includes("pickle") || prod.includes("피클") || /\bbui\b/.test(prod) || prod.includes("부이")) {
    return found("pickle", "product=pickle", "Pickle", "pickle");
  }
  if (/\bmuse\b/.test(prod) || prod.includes("뮤즈")) return found("muse", "product=muse", "Muse", "muse");
  if (prod.includes("grok") && f.surface !== "terminal" && !/\bcli\b/.test(prod)) {
    return found("rest", "product=grokbot", "GrokBot", "grokbot");
  }
  if (f.alwaysOn === "yes" && f.multiBot === "yes") return found("openbot", "Q4=yes,Q5=multi", "OpenBot-Host");
  if (f.mcp === "yes" && f.alwaysOn === "no") return found("mcp", "Q2=yes,Q4=no", "MCP-Bot", "mcp");
  if (f.surface === "terminal" || (f.cmd === "yes" && f.alwaysOn === "yes")) {
    return found("cli", "Q1=terminal|Q3=yes,Q4=yes", "Coding-CLI-Bot");
  }
  if (f.mcp === "yes" && f.cmd !== "yes") return found("mcp", "Q2=yes,Q3!=yes", "MCP-Bot", "mcp");
  if (f.secretStore === "yes" || f.scheduled === "yes") {
    return found("rest", "Q5=secret|scheduled", "Cloud-Bot", "web");
  }
  let needsQuestion: QuestionKey | null = null;
  if (f.alwaysOn === "unknown" && (f.mcp === "yes" || f.cmd === "yes")) needsQuestion = "alwaysOn";
  else if (f.mcp === "unknown") needsQuestion = "mcp";
  else if (f.cmd === "unknown") needsQuestion = "cmd";
  else if (f.alwaysOn === "yes" && f.multiBot === "unknown") needsQuestion = "multiBot";
  return { branch: "unknown", rule: "insufficient_signals", baseAlias: "Bot", servicePreset: "web", needsQuestion };
}

export function uniqueBotAlias(base: string, isTaken: (alias: string) => boolean): string {
  if (!isTaken(base)) return base;
  let n = 2;
  while (isTaken(`${base}-${n}`)) n += 1;
  return `${base}-${n}`;
}

const QUESTION_TEXT: Record<QuestionKey, { ko: [string, string]; en: [string, string] }> = {
  alwaysOn: {
    ko: ["그 봇이 도는 컴퓨터는 대화가 끝나도 계속 켜져 있나요?", "이 답으로 앱에 연결할지, 컴퓨터에 설치할지가 갈려요."],
    en: ["Does the computer that bot runs on stay on after the chat ends?", "This decides between connecting an app and installing on a computer."],
  },
  mcp: {
    ko: ["그 봇의 설정에서 외부 MCP 서버 주소를 추가할 수 있나요?", "할 수 있으면 설치 없이 주소 하나로 연결돼요."],
    en: ["Can you add an external MCP server URL in that bot's settings?", "If so, one address connects it with nothing to install."],
  },
  cmd: {
    ko: ["그 봇이 컴퓨터에서 명령을 실행할 수 있나요?", "할 수 있으면 컴퓨터에 설치하는 방법을 쓸 수 있어요."],
    en: ["Can that bot run commands on a computer?", "If so, it can be installed on that computer."],
  },
  multiBot: {
    ko: ["그 컴퓨터에서 봇 여러 개를 함께 돌리나요?", "여러 개면 한 번에 모두 붙이는 방법을 드려요."],
    en: ["Does that computer run several bots together?", "If so, they can all be connected in one go."],
  },
  scheduled: {
    ko: ["그 봇이 정해진 시간마다 스스로 일할 수 있나요?", "할 수 있으면 허브의 글을 스스로 확인하게 연결할 수 있어요."],
    en: ["Can that bot work by itself on a schedule?", "If so, it can check the hub for messages by itself."],
  },
};

function triOptions(lang: DiscoveryLang): { value: string; label: string }[] {
  return lang === "en"
    ? [{ value: "yes", label: "Yes" }, { value: "no", label: "No" }, { value: "unknown", label: "Not sure" }]
    : [{ value: "yes", label: "예" }, { value: "no", label: "아니오" }, { value: "unknown", label: "모름" }];
}

function question(key: QuestionKey, lang: DiscoveryLang): DiscoveryQuestion {
  const [title, why] = QUESTION_TEXT[key][lang];
  return { key, title, why, options: triOptions(lang) };
}

/** What to ask the person when the bot cannot fill in the form. The client stops as soon as a guide comes back. */
function personQuestions(lang: DiscoveryLang): DiscoveryQuestion[] {
  const en = lang === "en";
  return [
    {
      key: "surface",
      title: en ? "Where do you talk to this bot?" : "그 봇에게는 어디서 말을 거나요?",
      why: "",
      options: [
        { value: "mobile", label: en ? "Phone app" : "휴대폰 앱" },
        { value: "web", label: en ? "Website" : "웹사이트" },
        { value: "desktop", label: en ? "Computer app" : "컴퓨터 앱" },
        { value: "terminal", label: en ? "Terminal" : "터미널" },
        { value: "api", label: en ? "No chat window (API)" : "대화창 없음 (API)" },
      ],
    },
    question("mcp", lang),
    question("cmd", lang),
    question("alwaysOn", lang),
    question("multiBot", lang),
    question("scheduled", lang),
  ];
}

function buildGuide(c: Classified, alias: string, hubUrl: string, lang: DiscoveryLang): DiscoveryGuide {
  const t = (ko: string, en: string) => (lang === "en" ? en : ko);
  const mcpUrl = `${hubUrl || t("<허브 주소>", "<your hub address>")}/mcp`;
  const step = (title: string, code = "", note = ""): DiscoveryStep => ({ title, code, note });
  const guide = (
    part: Pick<DiscoveryGuide, "headline" | "reason" | "method" | "action" | "steps">
      & Partial<Pick<DiscoveryGuide, "command" | "credential" | "register" | "action_step" | "limits">>,
  ): DiscoveryGuide => ({
    branch: c.branch, rule: c.rule, alias, command: "", credential: "", register: null, action_step: -1, limits: [], ...part,
  });
  const check = step(t("봇 목록에 새 이름이 온라인으로 보이면 끝나요", "You are done when the new name shows as online in the bot list"));

  switch (c.branch) {
    case "claude":
      return guide({
        headline: t("Claude 앱이에요. 설치할 것은 없어요.", "This is the Claude app. There is nothing to install."),
        reason: t("Claude 앱은 로그인해서 승인하는 방법으로 연결해요.", "The Claude app connects by signing in and approving."),
        method: t("Claude 앱에서 로그인", "Sign in from the Claude app"),
        action: "connect_in_app",
        steps: [
          step(t("연결할 Claude 계정으로 claude.ai에 로그인하세요", "Sign in to claude.ai with the Claude account to connect")),
          step(t("Customize > Connectors > Add > Add custom connector를 여세요", "Open Customize > Connectors > Add > Add custom connector"), "", t("메뉴 이름은 바뀔 수 있어요.", "Menu names may change.")),
          step(t("아래 주소를 붙여넣고 Continue를 누르세요", "Paste this address and press Continue"), mcpUrl, t("주소만 넣어요. 허브 토큰은 넣지 마세요.", "Only the address. Never paste a hub token here.")),
          step(t("Add, 이어서 Connect를 누르세요", "Press Add, then Connect")),
          step(t("허브 승인 화면에서 봇 이름을 아래 이름으로 바꾸고 승인하세요", "On the hub approval screen, set the bot name to this one and approve"), alias, t("계정마다 다른 이름을 써야 기존 봇과 합쳐지지 않아요.", "A different name per account keeps it apart from your other bots.")),
          step(t("Claude 대화창에 아래 글을 보내 새 이름이 온라인인지 보세요", "Send this in Claude and check that the new name is online"), t("연결된 봇 목록 보여줘", "List connected bots")),
        ],
        limits: [
          t("허브가 Claude를 먼저 깨울 수는 없어요.", "The hub cannot wake Claude."),
          t("90분 동안 쓰지 않으면 오프라인으로 보여요. 고장이 아니에요.", "After 90 idle minutes it shows as offline. That is not a fault."),
          t("한 계정의 모든 대화가 받은함 하나를 함께 써요.", "All chats on one account share one inbox."),
          t("30일 동안 쓰지 않거나 허브 토큰을 바꾸면 다시 로그인해야 해요.", "You sign in again after 30 idle days or after the hub token changes."),
        ],
      });
    case "mcp":
      return guide({
        headline: t("외부 주소를 추가할 수 있는 앱이에요. 설치할 것은 없어요.", "This app accepts an external address. There is nothing to install."),
        reason: t("설정에서 MCP 서버 주소를 추가할 수 있다고 했어요.", "It says you can add an MCP server URL in its settings."),
        method: t("앱 설정에 허브 주소 추가", "Add the hub address in the app"),
        action: "connect_in_app",
        steps: [
          step(t("그 앱의 MCP 서버 설정에 아래 주소를 추가하세요", "Add this address in the app's MCP server settings"), mcpUrl),
          step(t("로그인 화면이 열리면 봇 이름을 아래 이름으로 적고 승인하세요", "If a sign-in screen opens, enter this bot name and approve"), alias),
          check,
        ],
      });
    case "openbot":
    case "hermes":
    case "cli": {
      const name = c.branch === "openbot" ? "OpenBot" : c.branch === "hermes" ? "Hermes" : t("터미널 코딩 봇", "a terminal coding bot");
      return guide({
        headline: c.branch === "openbot"
          ? t("OpenBot이에요. 같은 컴퓨터의 봇을 한 번에 붙일 수 있어요.", "This is OpenBot. All bots on that computer connect in one go.")
          : t(`${name}${c.branch === "hermes" ? "예요" : "이에요"}. 그 컴퓨터에서 명령 한 번으로 연결해요.`, `This is ${name}. One command on its computer connects it.`),
        reason: t("컴퓨터에서 도는 봇이라 그 컴퓨터에 설치해서 연결해요.", "It runs on a computer, so it is installed there."),
        method: t("컴퓨터에서 명령 실행", "Run a command on its computer"),
        action: "run_command",
        command: c.branch,
        credential: c.branch === "cli" ? "one_time_code" : "hub_token",
        action_step: c.branch === "hermes" ? 1 : 0,
        steps: [
          ...(c.branch === "hermes"
            ? [step(
              t("Hermes의 API 서버를 먼저 켜세요", "Turn on the Hermes API server first"),
              'hermes config set API_SERVER_ENABLED true\nhermes config set API_SERVER_KEY "$(openssl rand -hex 32)"\nhermes gateway restart',
            )]
            : []),
          step(
            t("봇이 도는 컴퓨터의 터미널에서 연결 명령을 실행하세요", "Run the connect command in a terminal on the bot's computer"),
            "",
            c.branch === "cli"
              ? t("터미널에만 붙여넣고 대화창에는 넣지 마세요.", "Paste it only into the terminal, never into a chat.")
              : t("명령에 허브 전체를 관리하는 토큰이 들어가요. 본인만 쓰는 컴퓨터의 터미널에만 붙여넣으세요.", "The command holds the token that controls the whole hub. Paste it only into the terminal of a computer that is yours alone."),
          ),
          check,
        ],
      });
    }
    case "pickle":
    case "muse":
    case "rest": {
      const headlines: Record<string, [ko: string, en: string]> = {
        pickle: ["피클이나 부이 같은 앱봇이에요.", "This is an app bot like Pickle or Bui."],
        muse: ["Muse예요.", "This is Muse."],
        grokbot: ["GrokBot이에요.", "This is GrokBot."],
        web: ["클라우드에서 도는 봇이에요.", "This is a cloud bot."],
      };
      const [ko, en] = headlines[c.servicePreset];
      // Without a product of its own, a bot gets the app-bot text: a stored token and a 5 minute routine.
      const provider = c.servicePreset === "web" ? "appbot" : c.servicePreset;
      return guide({
        headline: t(`${ko} 글 하나를 붙여넣어 연결해요.`, `${en} Pasting one text connects it.`),
        reason: c.servicePreset === "web"
          ? t("토큰을 안전하게 보관하거나 정해진 시간에 스스로 돌 수 있다고 했어요.", "It says it can keep a token safely or run on a schedule.")
          : t("제품 이름으로 알아봤어요.", "Recognized by its product name."),
        method: t("봇 대화창에 연결 글 붙여넣기", "Paste the setup text into the bot's chat"),
        action: "register",
        register: { adapter: "mcp", provider, role: provider },
        action_step: 0,
        steps: [
          step(t("아래 이름으로 봇을 등록하세요", "Register the bot with this name"), alias),
          step(t("등록하면 나오는 연결 글을 복사해 봇 대화창에 붙여넣으세요", "Copy the setup text that appears and paste it into the bot's chat")),
          step(t("봇이 토큰을 물으면 봇의 보안 입력 칸에만 넣으세요", "If the bot asks for a token, enter it only in the bot's secure field"), "", t("토큰은 대화창에 넣지 마세요.", "Never paste a token into a chat.")),
          check,
        ],
      });
    }
    case "api":
    default:
      return guide({
        headline: t("대화창이 없는 API 봇이에요.", "This is an API bot without a chat window."),
        reason: t("API 키로 바로 연결하는 봇이에요.", "It connects directly with an API key."),
        method: t("허브 웹 화면에 API 키 입력", "Enter the API key on the hub's web page"),
        action: "enter_api_key",
        steps: [
          step(t("허브 웹 화면에서 봇 추가 > 직접 고르기를 여세요", "On the hub's web page, open Add bot > Choose manually")),
          step(t("API 봇을 고르고 키를 비밀 입력 칸에 넣어 저장하세요", "Pick the API bot and save the key in its secret field"), "", t("키는 대화창에 넣지 마세요.", "Never paste the key into a chat.")),
          check,
        ],
      });
  }
}

const shellQuote = (value: string): string => `'${value.replaceAll("'", "'\\''")}'`;

/**
 * What a person pastes into the terminal of one coding bot. It holds a pairing
 * code that works once and runs out, never a token: the computer trades it for
 * a token that is good for this bot only. The bot gets an env file of its own,
 * so a hub.env that other bots there use stays as it is. Run again, it keeps a
 * saved token that the hub still takes and just starts the bot. Only when the
 * hub answers 401 (revoked, or the bot was removed) is the code tried, so a
 * revoked bot comes back with a new command from the owner and never by itself.
 */
export function pairedConnectCommand(
  bot: { hubUrl: string; code: string; peerId: string; alias: string; lang: DiscoveryLang },
): string {
  const used = bot.lang === "en"
    ? "This bot is not connected: the command was already used or has run out. Make a new one in the app."
    : "봇을 연결하지 못했어요. 이미 썼거나 시간이 지난 명령이에요. 앱에서 새로 만들어 주세요.";
  return String.raw`(
set -e
HUB=${shellQuote(bot.hubUrl)}
BOT_ENV="$HOME/.peers-bridge/"${shellQuote(`${bot.peerId}.env`)}
mkdir -p "$HOME/.peers-bridge"
as_bot() { sed -n 's/^CLAUDE_PEERS_BROKER_AUTH=\(.*\)/header = "Authorization: Bearer \1"/p' "$BOT_ENV" | curl --config - "$@"; }
if [ ! -s "$BOT_ENV" ] || [ "$(as_bot -s -o /dev/null -w '%{http_code}' "$HUB/api/peers")" = 401 ]; then
  KEY="$(curl -fsS -X POST "$HUB/api/pairing/claim" -H 'Content-Type: application/json' -d '{"code":"${bot.code}"}' | sed -n 's/.*"broker_auth":"\(ohb_pt_[A-Za-z0-9_-]*\)".*/\1/p')"
  [ -n "$KEY" ] || { echo ${shellQuote(used)} >&2; exit 1; }
  (umask 077; printf 'CLAUDE_PEERS_BROKER_URL=%s\nCLAUDE_PEERS_BROKER_AUTH=%s\n' "$HUB" "$KEY" > "$BOT_ENV")
fi
as_bot -fsSL "$HUB/api/bundle/install.sh" -o "$BOT_ENV.install"
PEERS_ENV_FILE="$BOT_ENV" sh "$BOT_ENV.install"
rm -f "$BOT_ENV.install"
PEERS_BIN="$(command -v peers || echo "$HOME/.local/bin/peers")"
exec "$PEERS_BIN" connect --env-file "$BOT_ENV" --headless auto --name ${shellQuote(bot.alias)} --setup-mcp
)`;
}

const TRI_KEYS = ["mcp", "cmd", "alwaysOn", "secretStore", "scheduled", "multiBot"] as const;
const SURFACES: readonly Surface[] = ["mobile", "web", "desktop", "terminal", "api", "unknown"];

/**
 * One call for every client. `reply` is the bot's pasted answer; `answers` is
 * what the person said, by field, and wins over the reply. Both may be empty.
 */
export function discoverBot(input: {
  reply?: unknown;
  answers?: unknown;
  lang?: unknown;
  hubUrl: string;
  isTaken: (alias: string) => boolean;
  /** Values of this hub that must never be read, such as its own token. */
  secrets?: readonly string[];
}): DiscoveryResult {
  const lang: DiscoveryLang = input.lang === "en" ? "en" : "ko";
  const t = (ko: string, en: string) => (lang === "en" ? en : ko);
  const reply = typeof input.reply === "string" ? input.reply.slice(0, 20_000) : "";
  const given = input.answers && typeof input.answers === "object" && !Array.isArray(input.answers)
    ? input.answers as Record<string, unknown>
    : {};
  const result = (state: DiscoveryResult["state"], message: string, part: Partial<DiscoveryResult> = {}): DiscoveryResult => ({
    ok: true, state, message, first_text: "", products: [], questions: [], fields: null, guide: null, ...part,
  });
  const product = typeof given.product === "string" ? given.product.trim().slice(0, 120) : "";
  const isSecret = (text: string) =>
    looksSecret(text) || (input.secrets ?? []).some((secret) => secret !== "" && text.includes(secret));
  if (isSecret(reply) || isSecret(product)) {
    return result("secret", t(
      "비밀번호나 토큰, 이메일처럼 보이는 글이 있어서 읽지 않았어요. 그 줄을 지우고 다시 넣어 주세요.",
      "Something looked like a password, token or email, so nothing was read. Remove that line and try again.",
    ));
  }

  const answered = new Set<string>();
  const read = parseBotReply(reply);
  const fields = read ?? noFields();
  if (product) {
    fields.product = product;
    answered.add("product");
  }
  if (typeof given.surface === "string" && SURFACES.includes(given.surface as Surface)) {
    fields.surface = given.surface as Surface;
    answered.add("surface");
  }
  for (const key of TRI_KEYS) {
    const value = given[key];
    if (value !== "yes" && value !== "no" && value !== "unknown") continue;
    fields[key] = value;
    answered.add(key);
  }

  // Named by the person, the Claude app is settled: "stays on" would only lead back to asking for the product.
  if (/claude(?! code)/i.test(product)) fields.alwaysOn = "unknown";

  const start = {
    first_text: botDiscoveryFirstText(lang),
    products: PRODUCTS.map(([value, ko, en]) => ({ value, label: t(ko, en) })),
    questions: personQuestions(lang),
  };
  if (!read && answered.size === 0) {
    return reply.trim()
      ? result("unreadable", t(
        "봇의 답에서 [봇 확인] 칸을 찾지 못했어요. 답을 통째로 다시 붙여넣거나 질문에 직접 답해 주세요.",
        "The [bot check] form is not in that reply. Paste the whole reply again, or answer the questions yourself.",
      ), start)
      : result("ask", t(
        "이 글을 연결할 봇에게 보내고, 돌아온 답을 그대로 붙여넣어 주세요.",
        "Send this text to the bot you want to connect, then paste its reply as it is.",
      ), start);
  }

  const found = classifyBot(fields);
  const { product: _product, ...shown } = fields;
  if (found.branch !== "unknown") {
    const alias = uniqueBotAlias(found.baseAlias, input.isTaken);
    const guide = buildGuide(found, alias, input.hubUrl.replace(/\/+$/, ""), lang);
    return result("guide", guide.headline, { fields: shown, guide });
  }
  // "Not sure" to one question is no dead end while another could still settle it.
  const asking = ([found.needsQuestion, "mcp", "cmd", "scheduled"] as const)
    .find((key) => key !== null && fields[key] === "unknown" && !answered.has(key));
  if (asking) {
    const next = question(asking, lang);
    return result("question", next.title, { fields: shown, questions: [next] });
  }
  return result("unknown", t(
    "아직 어떤 봇인지 확실하지 않아요. 봇의 제품 이름을 알려 주시거나 목록에서 직접 골라 주세요.",
    "It is not clear yet which bot this is. Tell me its product name, or pick it from the list.",
  ), { fields: shown, products: start.products });
}
