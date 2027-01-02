// Organization review: HubBot's standing look over the whole hub.
//
// Other parts keep one thing true each (a slot, a task status, a date). Nobody
// looked at the organization as a whole, asked why something does not move, and
// came back later to see whether the fix held. This module does.
//
//   1. Watch. Plain code finds signals: work without an owner or a next step,
//      an approval nothing followed, a request without a conclusion, a room
//      with talk but no work, records nobody touched for days, a failure that
//      keeps coming back. This costs no LLM call.
//   2. Diagnose. Only new signals and cases that are due go to HubBot (Rust
//      `/internal/org-review`, no tools), a few at a time, each with its records.
//      It answers: fine, waiting, or a problem with a cause and one act.
//      With `org_cases` on, what it calls a problem is then looked into with
//      tools that only read, and so are a few things the code did not flag.
//   3. Fix. The broker checks the answer against what it offered. Records among
//      the owner's own bots (a status, a slot, an assignee, a connection) are
//      corrected on the spot (`org_corrections`). Otherwise a bot is asked, inside
//      its own work. What only a person can decide waits for the daily briefing.
//   4. Check again. Plain code looks whether a correction held; one that did not
//      comes back here for another way. Every problem gets a time to look again,
//      and a fix is looked at once more a week later: old ways tend to come back.
//
// Limits keep it from becoming noise itself: few cases per look, few messages
// per look and per day, one open question per bot, two tries per problem, and
// no new fixes while too many are still settling.
//
// Runtime dependencies are injected, so this module never imports the broker.

import type { Database } from "bun:sqlite";
import { continuesRequest } from "./hubbot_request_thread";
import { type CaseFinding, type CaseNote, type CaseSource, type OrgCases } from "./org_cases";
import { CORRECTION_ACTS, CORRECTION_LABEL, type CorrectionAct, type CorrectionOffer, type CorrectionRow, type OrgCorrections } from "./org_corrections";

export const ORG_REVIEW_MESSAGE_PREFIX = "[조직 점검]";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/** Kept small: a long read makes the LLM slow enough to time out. A backlog takes several looks. */
const MAX_CASES = 2;
/** After a look without an answer, the next one reads less. */
const RETRY_CASES = 1;
const BACKLOG_GAP_MS = 10 * MINUTE_MS;
/** A case the answer left out is asked again this often, by itself, before it waits. */
const MAX_LEFT_OUT = 3;
const MAX_ATTEMPTS = 4;
const MAX_ASKS_PER_LOOK = 3;
const MAX_ASKS_PER_DAY = 12;
/** Fixes that have not settled yet. Above this, new problems wait their turn. */
const MAX_OPEN_FIXES = 6;
const MAX_TRIES = 2;
/** A case that keeps "waiting" this often needs a person to look at it. */
const MAX_WAITS = 6;
const MAX_UNJUDGED = 3;
/** A bot that answered gets this long to finish its message before HubBot reads it. */
const ANSWER_SETTLE_MS = 10 * MINUTE_MS;
const REPLY_WAIT_MS = DAY_MS;
/** A bot that says nothing at all this long after HubBot wrote to it counts as silent. */
const SILENT_MS = 4 * HOUR_MS;
/** Woken as often as the wake-up allows, a bot has been asked enough: less waiting is needed. */
const WOKEN_SILENT_MS = 2 * HOUR_MS;
/** Work moves on after this long. A shorter silence gets a new connection first. */
const LONG_SILENT_MS = 12 * HOUR_MS;
/** New words of an owner are read soon, but one busy task is not read again and again. */
const NEWS_GAP_MS = 2 * HOUR_MS;
const NEWS_FINE_GAP_MS = 6 * HOUR_MS;
/** Work that is due within a day, or whose owner is silent, is not left for half a day. */
const SOON_HOURS = 3;
const SILENT_HOURS = 6;
/** What the wake-up calls the outage of a slot it gave up on. */
const STALLED_SLOT_RE = /^일정 #(\d+) 멈춤/u;
const MAX_FIXES_PER_LOOK = 4;
const SETTLE_CHECK_MS = 7 * DAY_MS;
const TOLD_AGAIN_MS = 3 * DAY_MS;
const BRIEFING_LEAD_MS = 45 * MINUTE_MS;
/** What waits for the briefing is read once more this long before it: overnight, much settles by itself. */
const BRIEFING_RECHECK_MS = 150 * MINUTE_MS;
/** A person reads one short briefing. The rest waits for the next one, most pressing first. */
const MAX_TOLD_PER_BRIEFING = 3;
/** Nothing new is likely while a person thinks it over, so do not pay for looks. */
const PERSON_CHECK_HOURS = 24;
/** Cases taken on before are followed a few at a time. The next look goes on with the rest. */
const MAX_FOLLOWED = 3;
/** Looking into cases stops here, so that the next look and the briefing are not held up. */
const STUDY_MS = 20 * MINUTE_MS;
/** How long a reconnection gets before its work is looked at. */
const CALLED_BACK_HOURS = 2;
/** When to try again with a case that the daily limit left unread. */
const OVER_LIMIT_HOURS = 2;
/** Waking a person is for outages. A decision is asked from this hour on, until that one. */
const ASK_FROM_HOUR = 7;
const ASK_UNTIL_HOUR = 23;
const MAX_ASKED_NOW_PER_DAY = 3;

const EVENT_LOOKBACK_MS = 2 * DAY_MS;
/** An event that is still open is followed longer than a new one is picked up. */
const EVENT_FOLLOW_MS = 5 * DAY_MS;
const EVENT_SETTLE_MS = 45 * MINUTE_MS;
const ROOM_LOOKBACK_MS = 14 * DAY_MS;
const ROOM_QUIET_MS = HOUR_MS;
const LEDGER_STALE_MS = 3 * DAY_MS;
/** An error that stopped coming back is not "again and again" any more. */
const DEFECT_FRESH_MS = DAY_MS;
const LEDGER_LOOKBACK_MS = 30 * DAY_MS;
const ROUTINE_LOOKBACK_MS = 5 * DAY_MS;
const INCIDENT_AGE_MS = 6 * HOUR_MS;
/** One bot with this many open tasks is worth a look: is it too much, and who has room? */
const HEAVY_LOAD = 5;

const WITHIN_LIMITS = "(이미 맡았거나 승인된 범위 안에서만 진행해 주세요. 돈, 삭제, 외부 발송·발행, 배포, 비밀값이 필요하면 하지 말고 무엇이 필요한지 알려 주세요. 이 메시지에 답글로, 한 일과 다음 단계·날짜를 짧게 적어 주세요.)";

export type OrgArea = "owner" | "progress" | "promise" | "failure" | "record";
const AREA_LABEL: Record<OrgArea, string> = {
  owner: "담당", progress: "진행", promise: "약속 이행", failure: "되풀이 실패", record: "기록",
};

/** `person`: a decision or a second failed try, already queued for the briefing. */
type CaseState = "fine" | "waiting" | "problem" | "person" | "fixed" | "closed";

export interface OrgReviewBot {
  id: string;
  name: string;
  /** What it does, so that HubBot picks by fit and never by a fixed name. */
  does: string;
  online: boolean;
  muted: boolean;
  /** In the middle of a turn right now. */
  working: boolean;
  /** Runs at an outside provider. Nothing is handed to it without asking. */
  outside: boolean;
}

export interface OrgReviewAnswer {
  cases: unknown[];
  inputTokens?: number | null;
  outputTokens?: number | null;
}

export interface OrgReviewDeps {
  db: Database;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** Null when no answer came. */
  askHubBot: (look: Record<string, unknown>) => Promise<OrgReviewAnswer | null>;
  /** Every bot that can be given work, online or not. Never hosts or people. */
  listBots: () => OrgReviewBot[];
  isHuman: (id: string) => boolean;
  peerLabel: (id: string) => string;
  /** Progress fillers and relayed cards that are not HubBot's own words. */
  isNoise: (fromId: string, text: string) => boolean;
  timeZone: () => string;
  redact: (text: string) => string;
  /** Sends as HubBot and returns the message id, or null when it did not go out. */
  sendToBot: (botId: string, text: string) => number | null;
  corrections: OrgCorrections;
  /** Lets HubBot look into a case by itself. Without it the review stands alone. */
  cases?: OrgCases;
  /** Asks the person at once, for what cannot wait for the briefing. False when it did not go out. */
  askNow?: (item: { key: string; botId: string | null; dueAt: string; title: string; summary: string }) => boolean;
  /** True while another module takes every decision and spreads them over the briefings by itself. */
  asksEveryDecision?: () => boolean;
  /** A case ended by itself: whoever still asks about it can stop. */
  onSettled?: (key: string) => void;
  /** Rust judges a text that would set a bot to work: false when a person has to decide first, null when no judgement came. */
  mayGoAhead: (what: string, text: string) => Promise<boolean | null>;
  queueBriefing: (item: { key: string; decision: boolean; botId: string | null; title: string; summary: string }) => void;
  /** Posts or clears one incident line at once. For a bot that stays silent, not for findings. */
  setIncident: (target: string, detail: string, open: boolean) => void;
  /** Epoch ms of the next daily briefing, or null when there is none. */
  nextBriefingAt: () => number | null;
  /** Rooms that only receive reports. Nobody works there. */
  reportRoomIds: () => string[];
  hubBotId: string;
  settings: { tickMs: number; gapMs: number; stalledMs: number };
}

interface CaseRow {
  key: string;
  area: OrgArea;
  title: string;
  state: CaseState;
  fingerprint: string;
  next_at: string;
  looked_at: string;
  opened_at: string;
  fixed_at: string;
  told_at: string;
  stage: string;
  cause: string;
  summary: string;
  done_when: string;
  tries: number;
  waits: number;
  bot_id: string;
  message_id: number | null;
  /** Every message sent for this case. A late reply may quote an earlier one. */
  message_ids: string;
  asked_at: string;
  message: string;
  /** Times a fix slipped back. */
  slips: number;
  /** Set while an incident stands for a bot that never answered. */
  incident: string;
  /** What the next briefing should say, until it is chosen for one. */
  pending: string;
  /** 1 when a person has to decide, 0 when it is only good to know. */
  decision: number;
}

type Signal = {
  key: string;
  area: OrgArea;
  title: string;
  /** Lower goes first. */
  rank: number;
  /** What the case looked like. Kinds with `onChange` are read again only when this moved. */
  fingerprint: string;
  /** New trouble that does not wait for the planned time of the next look. */
  trouble?: boolean;
  onChange?: boolean;
  /** An event is read once. Standing trouble is read again after this many hours. */
  again: number | "never";
  /** What the code saw, in plain words. */
  seen: string[];
  records: () => Record<string, unknown>;
  /** What the code could put right here. HubBot picks one of these, or none. */
  offers?: CorrectionOffer[];
  /** Newest word of the people who do the work. A case is read again when it is newer than the last look. */
  news?: string;
  /** Longest wait before the next look, in hours. */
  within?: number;
  /** Owners that left HubBot's messages without a word. */
  quiet?: string[];
  /** Due soon while its owner says nothing: waiting for the date is not an answer. */
  pressing?: boolean;
  /** Nobody is on it: every owner is cut off, gone or silent. */
  unattended?: boolean;
  /** The bot to call back first, when every owner is cut off. */
  gone?: string;
  /** When the next step or the whole is due. */
  dueAt?: string;
  /** Something the code saw that only a closer look can judge. */
  hint?: string;
  /** Why HubBot wants to read it, in its own words. Not something the code saw. */
  why?: string;
  /** The sign that opened this case is gone. */
  over?: boolean;
};

type Case = { signal: Signal; row: CaseRow | null; payload: Record<string, unknown>; text: string; offers: CorrectionOffer[] };

type Verdict = {
  verdict: "fine" | "waiting" | "problem";
  hours: number | null;
  stage: string;
  cause: string;
  act: "ask_bot" | "decide" | "tell" | CorrectionAct;
  /** The offer this answer takes up, when it does. */
  offer: CorrectionOffer | null;
  quote: string;
  inHours: number;
  botId: string;
  message: string;
  doneWhen: string;
  summary: string;
  quoted: boolean;
  /** Rests on a closer look, not on the first glance. */
  studied?: boolean;
};

type TaskRow = {
  id: number; title: string; description: string; status: string; assignees_json: string; updates_json: string;
  room_id: string | null; created_at: string; due_at: string | null; auto_created: number | null;
};
type SlotRow = { id: number; task_id: number | null; bot_id: string; title: string; scheduled_at: string; status: string; wakeup_count: number; last_wakeup_at: string | null; last_wakeup_skip_reason: string | null; last_wakeup_reply_message_id: number | null; updated_at: string; updated_by: string | null; why: string; details: string };
type MessageRow = { id: number; from_id: string; to_id: string | null; text: string; sent_at: string; room_id: string | null };
type LedgerRow = { id: number; bot_id: string; topic: string; status: string; summary: string; next_action: string; updated_at: string; needs_ceo_decision: number };

function iso(ms: number): string {
  return new Date(ms).toISOString();
}

function clip(text: string, max: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length <= max ? line : `${line.slice(0, max - 1)}…`;
}

/** The outcome often stands at the end, so keep both ends. */
function ends(text: string, head: number, tail: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length <= head + tail ? line : `${line.slice(0, head)} … ${line.slice(-tail)}`;
}

function parseList(raw: string | null | undefined): unknown[] {
  try {
    const parsed = JSON.parse(raw || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function idList(raw: string | null | undefined): string[] {
  return parseList(raw).map((item) => String(item).trim()).filter(Boolean);
}

function words(text: string): Set<string> {
  return new Set(text.toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) ?? []);
}

/** How many words of `subject` stand in `text`. Orders records, decides nothing. */
function overlap(subject: Set<string>, text: string): number {
  const lower = text.toLowerCase();
  let hits = 0;
  for (const word of subject) if (lower.includes(word)) hits += 1;
  return hits;
}

/** Finished, as a statement. */
const FINISHED = /완료|끝났|끝냈|끝남|마쳤|마쳐|마무리(했|됐|함|됨)|종료(했|됐|함|됨)|처리(했|됐|함|됨)|반영(했|됐|함|됨)|\b(done|finished|completed?|closed|merged|shipped)\b/iu;
/** A plan, a condition, a question or a "not yet". */
const NOT_YET = /[?？]|(되|나|하|치|료)면|려면|예정|겠습니다|할게|할께|까요|나요|아직|못\s?(했|함|하)|안\s?(됐|했|됨|끝)|미완료|않았|중(입니다|이에요|임)|\b(until|when|once|if|will|not|partly|almost)\b/iu;

/**
 * Does the quote stand in these words, in a sentence that can carry it? HubBot
 * reads the whole; this only stops the plainly wrong ones without a model.
 */
export function saysSo(texts: string[], quote: string, finished: boolean): boolean {
  if (quote.length < (finished ? 6 : 4)) return false;
  return texts.some((raw) => {
    const line = raw.replace(/\s+/g, " ");
    const from = line.indexOf(quote);
    if (from < 0) return false;
    if (!finished) return true;
    const isEnd = (at: number) => /[.!?。？！]/u.test(line[at]!) && (at + 1 >= line.length || line[at + 1] === " ");
    let start = from;
    while (start > 0 && !isEnd(start - 1)) start -= 1;
    let end = from + quote.length;
    while (end < line.length && !isEnd(end - 1)) end += 1;
    const sentence = line.slice(start, Math.min(line.length, end + 1));
    return FINISHED.test(sentence) && !NOT_YET.test(sentence);
  });
}

const marks = (values: readonly unknown[]): string => values.map(() => "?").join(", ");

export function ensureOrgReviewSchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS org_review_cases (
    key TEXT PRIMARY KEY,
    area TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '',
    next_at TEXT NOT NULL DEFAULT '',
    looked_at TEXT NOT NULL DEFAULT '',
    opened_at TEXT NOT NULL DEFAULT '',
    fixed_at TEXT NOT NULL DEFAULT '',
    told_at TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    cause TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    done_when TEXT NOT NULL DEFAULT '',
    tries INTEGER NOT NULL DEFAULT 0,
    waits INTEGER NOT NULL DEFAULT 0,
    bot_id TEXT NOT NULL DEFAULT '',
    message_id INTEGER,
    message_ids TEXT NOT NULL DEFAULT '[]',
    asked_at TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    slips INTEGER NOT NULL DEFAULT 0,
    incident TEXT NOT NULL DEFAULT '',
    pending TEXT NOT NULL DEFAULT '',
    decision INTEGER NOT NULL DEFAULT 0
  )`);
  db.run("CREATE INDEX IF NOT EXISTS idx_org_review_cases_state ON org_review_cases(state, next_at)");
  db.run(`CREATE TABLE IF NOT EXISTS org_review_looks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    cases INTEGER NOT NULL,
    problems INTEGER NOT NULL DEFAULT 0,
    messages INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER,
    output_tokens INTEGER,
    duration_ms INTEGER NOT NULL DEFAULT 0
  )`);
  if (!(db.query("PRAGMA table_info(org_review_looks)").all() as Array<{ name: string }>).some((column) => column.name === "fixes")) {
    db.run("ALTER TABLE org_review_looks ADD COLUMN fixes INTEGER NOT NULL DEFAULT 0");
  }
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_from ON messages(from_id, id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(room_id, id)");
}

export function createOrgReviewModule(deps: OrgReviewDeps) {
  const { db, settings } = deps;
  let running = false;
  let timer: ReturnType<typeof setInterval> | null = null;
  let failures = 0;
  /** Not before this time. Lost on restart, which only means one look sooner. */
  let notBefore = 0;
  /** Cases the last answers said nothing about, with how often. Lost on restart, then they wait their hours. */
  const leftOut = new Map<string, number>();

  // Clean first, cut second: half a key no longer looks like one.
  const text = (value: string | null | undefined, max: number): string => clip(deps.redact(value ?? ""), max);
  const both = (value: string | null | undefined, head: number, tail: number): string => ends(deps.redact(value ?? ""), head, tail);

  function localTime(isoTime: string): string {
    const ms = Date.parse(isoTime);
    if (!Number.isFinite(ms)) return isoTime;
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: deps.timeZone(), year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(ms));
    const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
    return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
  }

  function getCase(key: string): CaseRow | null {
    return db.query("SELECT * FROM org_review_cases WHERE key = ?").get(key) as CaseRow | null;
  }

  const EMPTY: Omit<CaseRow, "key" | "area" | "title" | "state"> = {
    fingerprint: "", next_at: "", looked_at: "", opened_at: "", fixed_at: "", told_at: "", stage: "", cause: "", summary: "",
    done_when: "", tries: 0, waits: 0, bot_id: "", message_id: null, message_ids: "[]", asked_at: "", message: "", slips: 0, incident: "", pending: "", decision: 0,
  };
  const COLUMNS = ["key", "area", "title", "state", ...Object.keys(EMPTY)] as Array<keyof CaseRow>;

  function saveCase(key: string, patch: Partial<CaseRow> & Pick<CaseRow, "area" | "title" | "state">): void {
    const next = { ...EMPTY, ...(getCase(key) ?? {}), ...patch, key } as CaseRow;
    db.run(
      `INSERT INTO org_review_cases (${COLUMNS.join(", ")}) VALUES (${marks(COLUMNS)})
       ON CONFLICT(key) DO UPDATE SET ${COLUMNS.filter((column) => column !== "key").map((column) => `${column} = excluded.${column}`).join(", ")}`,
      COLUMNS.map((column) => next[column]),
    );
  }

  // -- Watch ---------------------------------------------------------------

  function latestLedger(botIds: string[], taskId: number | null, limit: number): LedgerRow[] {
    if (!botIds.length && taskId === null) return [];
    return db.query(
      `SELECT * FROM shared_states WHERE superseded_by IS NULL AND poison_flagged = 0
          AND (task_id = ? ${botIds.length ? `OR (task_id IS NULL AND bot_id IN (${marks(botIds)}))` : ""})
        ORDER BY (task_id IS NOT NULL) DESC, updated_at DESC LIMIT ?`,
    ).all(taskId, ...botIds, limit) as LedgerRow[];
  }

  const ledgerView = (row: LedgerRow) => ({
    at: localTime(row.updated_at), by: deps.peerLabel(row.bot_id), topic: text(row.topic, 100), status: row.status,
    summary: text(row.summary, 260), next_action: text(row.next_action, 160),
    ...(row.needs_ceo_decision ? { waits_for_person: true } : {}),
  });
  const messageView = (row: MessageRow, head = 160, tail = 120) => ({
    at: localTime(row.sent_at), from: deps.isHuman(row.from_id) ? "대표님" : deps.peerLabel(row.from_id), text: both(row.text, head, tail),
  });

  /** What the owners of a task said about it, oldest first: its log, its own room and the records tied to it. */
  function ownerWords(task: TaskRow, owners: string[]): Array<{ at: string; by: string; text: string }> {
    const workers = owners.filter((id) => id !== deps.hubBotId);
    if (!workers.length) return [];
    const log = (parseList(task.updates_json) as Array<{ at?: string; by?: string; kind?: string; text?: string }>)
      .filter((entry) => entry.by !== undefined && workers.includes(entry.by) && entry.kind !== "status" && entry.at && entry.text)
      .map((entry) => ({ at: entry.at!, by: entry.by!, text: entry.text! }));
    // Only the task's own room: elsewhere a bot also talks about other work.
    const room = db.query(
      `SELECT sent_at AS at, from_id AS by, text FROM messages WHERE room_id = ? AND from_id IN (${marks(workers)}) AND COALESCE(from_kind, '') != 'system' ORDER BY id DESC LIMIT 3`,
    ).all(`task:${task.id}`, ...workers) as Array<{ at: string; by: string; text: string }>;
    const records = db.query(
      `SELECT updated_at AS at, bot_id AS by, summary AS text FROM shared_states WHERE task_id = ? AND bot_id IN (${marks(workers)}) AND superseded_by IS NULL AND poison_flagged = 0
        ORDER BY updated_at DESC LIMIT 3`,
    ).all(task.id, ...workers) as Array<{ at: string; by: string; text: string }>;
    return [...log, ...room, ...records].filter((word) => word.at > task.created_at && word.text.trim())
      .sort((a, b) => a.at < b.at ? -1 : 1).slice(-6);
  }

  /** HubBot's messages that a bot left without a word to anybody, or null when it spoke since. */
  function silence(botId: string, nowMs: number, heard = "", afterMs = SILENT_MS): { since: string; messages: MessageRow[] } | null {
    const at = (sql: string) => (db.query(sql).get(botId) as { at: string | null }).at ?? "";
    const spoke = [
      heard, at("SELECT MAX(sent_at) AS at FROM messages WHERE from_id = ? AND COALESCE(from_kind, '') != 'system'"),
      at("SELECT MAX(updated_at) AS at FROM shared_states WHERE bot_id = ?"),
    ].sort().at(-1)!;
    const messages = (db.query("SELECT * FROM messages WHERE from_id = ? AND to_id = ? AND sent_at > ? AND sent_at > ? ORDER BY id LIMIT 10")
      .all(deps.hubBotId, botId, spoke, iso(nowMs - ROOM_LOOKBACK_MS)) as MessageRow[]).filter((row) => row.text?.trim() && !deps.isNoise(row.from_id, row.text));
    return messages.length && messages[0]!.sent_at < iso(nowMs - afterMs) ? { since: messages[0]!.sent_at, messages } : null;
  }

  /** Woken as often as the wake-up allows, and not a word came back. What was answered is not this. */
  const sleptThrough = (slot: SlotRow, nowMs: number): boolean => slot.status === "pending" && slot.scheduled_at <= iso(nowMs)
    && slot.last_wakeup_skip_reason === "max_wakeups_reached" && !slot.last_wakeup_reply_message_id
    && slot.last_wakeup_at !== null && slot.last_wakeup_at < iso(nowMs - HOUR_MS);

  /** Open work that nothing carries on: no next step, past its time, or nobody there to do it. */
  function taskSignals(nowMs: number, bots: Map<string, OrgReviewBot>, wanted: Map<string, string>): Signal[] {
    const now = iso(nowMs);
    const tasks = db.query("SELECT * FROM tasks WHERE status IN ('queued', 'in_progress') ORDER BY id").all() as TaskRow[];
    const slots = db.query("SELECT * FROM bot_schedules WHERE task_id IS NOT NULL AND status != 'done' ORDER BY scheduled_at").all() as SlotRow[];
    const series = new Set((db.query("SELECT DISTINCT task_id FROM bot_schedule_series WHERE active = 1 AND task_id IS NOT NULL").all() as
      Array<{ task_id: number }>).map((row) => row.task_id));
    // The status check already looks after these.
    const checking = new Set((db.query("SELECT task_id FROM task_status_checks WHERE state = 'due' OR (state = 'waiting' AND deadline_at > ?)").all(now) as
      Array<{ task_id: number }>).map((row) => row.task_id));
    const out: Signal[] = [];
    for (const task of tasks) {
      if (checking.has(task.id)) continue;
      const owners = idList(task.assignees_json);
      const workers = owners.map((id) => bots.get(id)).filter((bot): bot is OrgReviewBot => bot !== undefined);
      const open = slots.filter((slot) => slot.task_id === task.id);
      const next = open.find((slot) => slot.scheduled_at > now && slot.status !== "hold");
      const said = ownerWords(task, owners);
      // Held work was set aside on purpose, until its owner says something new or its time is long past.
      const holds = open.filter((slot) => slot.status === "hold");
      const news = holds.filter((slot) => said.some((word) => word.at > slot.updated_at));
      const stale = holds.filter((slot) => !news.includes(slot) && slot.scheduled_at < iso(nowMs - DAY_MS) && slot.updated_at < iso(nowMs - DAY_MS));
      // A slot that just came up is the wake-up's business.
      // Once the wake-up has used up its tries, a later deadline does not carry this step.
      const woken = open.find((slot) => sleptThrough(slot, nowMs) && !bots.get(slot.bot_id)?.working);
      const carried = !woken && (next !== undefined || series.has(task.id)
        || open.some((slot) => slot.status === "hold" ? !news.includes(slot) && !stale.includes(slot)
          // A deferred slot only carries its work until the time it was put off to.
          : slot.scheduled_at > iso(nowMs - DAY_MS)));
      const updates = parseList(task.updates_json) as Array<{ at?: string; by?: string; kind?: string; text?: string }>;
      const lastWord = updates.filter((entry) => entry.by !== undefined && owners.includes(entry.by) && entry.at)
        .map((entry) => entry.at!).sort().at(-1) ?? task.created_at;
      const idleMs = nowMs - Date.parse(lastWord);
      const seen: string[] = [];
      let area: OrgArea = "progress";
      let rank = 5;
      let gone: string | undefined;
      if (task.due_at && task.due_at < now) {
        seen.push(`업무 기한 ${localTime(task.due_at)}이 지남`);
        rank = 1;
      }
      const late = open.find((slot) => slot.status === "pending" && slot.scheduled_at < iso(nowMs - DAY_MS)
        && (slot.last_wakeup_at ?? "") < iso(nowMs - 2 * HOUR_MS));
      if (late) {
        seen.push(`예정 시각 ${localTime(late.scheduled_at)}에서 하루 넘게 지났는데 일정이 그대로임(깨운 횟수 ${late.wakeup_count})`);
        rank = 1;
      } else if (woken) {
        seen.push(`일정 “${text(woken.title, 60)}”의 때(${localTime(woken.scheduled_at)})가 되어 ${woken.wakeup_count}번 깨웠지만 그대로임`);
        rank = 1;
      }
      // HubBot's own future slot is an owner and a next step.
      if (!workers.length && !(owners.includes(deps.hubBotId) && next)) {
        seen.push(owners.includes(deps.hubBotId) ? "맡은 봇이 없고 허브봇 이름으로만 되어 있음" : "맡은 봇이 지금 허브에 없음");
        area = "owner";
        rank = Math.min(rank, 2);
      } else if (workers.length && workers.every((bot) => !bot.online) && idleMs > 6 * HOUR_MS) {
        seen.push("맡은 봇이 모두 연결이 끊겨 있음");
        area = "owner";
        // What was put on hold on purpose waits for its reason, not for its bot.
        if (!holds.length) gone = workers.find((bot) => !bot.outside && !bot.muted)?.id;
        rank = Math.min(rank, 2);
      }
      const working = workers.some((bot) => bot.online && bot.working);
      if (news.length) {
        const word = said.at(-1)!;
        // Leave the owner time to finish what it is saying.
        if (word.at < iso(nowMs - ANSWER_SETTLE_MS)) {
          seen.push(`일정이 보류된 뒤(${localTime(news[0]!.updated_at)}) 담당이 ${localTime(word.at)}에 새로 말함. 끝났거나 보류할 까닭이 없어졌는지 볼 차례`);
          rank = Math.min(rank, 1);
        }
      } else if (stale.length && !next) {
        seen.push(`보류한 일정의 시각 ${localTime(stale[0]!.scheduled_at)}이 하루 넘게 지남. 보류할 까닭이 아직 있는지 볼 차례`);
      } else if (!carried && !woken && idleMs >= settings.stalledMs && !working) {
        seen.push(`다음 단계나 날짜가 없고 담당의 마지막 말이 ${localTime(lastWord)}임`);
      }
      const soon = task.due_at !== null && task.due_at > now && task.due_at < iso(nowMs + DAY_MS);
      const quiet = !carried || soon ? workers.flatMap((bot) => {
        const spoke = said.filter((word) => word.by === bot.id).at(-1)?.at;
        const found = bot.working ? null : silence(bot.id, nowMs, spoke, woken?.bot_id === bot.id ? WOKEN_SILENT_MS : SILENT_MS);
        return found ? [{ bot, ...found }] : [];
      }) : [];
      // With others still on it, one short silence is no trouble yet.
      const silent = quiet.length === workers.length ? quiet : quiet.filter((item) => item.since < iso(nowMs - LONG_SILENT_MS));
      if (silent.length) {
        const count = silent.reduce((sum, item) => sum + item.messages.length, 0);
        const who = workers.length > silent.length ? `담당 중 ${silent.map((item) => item.bot.name).join(", ")}이(가)` : "담당이";
        seen.push(`허브봇이 ${localTime(silent.map((item) => item.since).sort()[0]!)}부터 보낸 글 ${count}통에 ${who} 아무 말이 없음`);
        rank = Math.min(rank, soon ? 0 : 1);
      }
      const asked = wanted.get(`task:${task.id}`);
      const why = seen.length ? undefined : asked;
      if (why) seen.push(why);
      if (!seen.length) continue;
      const offers: CorrectionOffer[] = [];
      // A slot that is still to come is work that has not happened yet.
      if (said.length && !series.has(task.id) && !open.some((slot) => slot.scheduled_at > now)) {
        const own = task.auto_created === 1;
        offers.push({
          act: "close_task", taskId: task.id, words: said.map((word) => word.text),
          what: own ? "담당이 끝냈다고 한 업무를 완료로 바꾸고 때가 지난 일정을 닫음" : "담당이 끝냈다고 한 업무를 대표님 확인 대기로 옮김",
        });
      }
      for (const slot of news.slice(0, 1)) {
        // What a person held, a person lets go.
        if (slot.last_wakeup_skip_reason === "bot_offline_auto_hold" || slot.updated_by === "dashboard" || (slot.updated_by && deps.isHuman(slot.updated_by))) continue;
        offers.push({
          act: "resume_slot", taskId: task.id, slotId: slot.id, words: said.filter((word) => word.at > slot.updated_at).map((word) => word.text),
          what: `보류한 일정 “${text(slot.title, 60)}”을 in_hours 뒤로 다시 잡음`,
        });
      }
      const reachable = workers.filter((bot) => bot.online && !bot.outside);
      if (!open.length && !series.has(task.id) && reachable.length && !silent.length) {
        const several = workers.length > 1;
        offers.push({
          act: "book_check", taskId: task.id, ...(several ? { owners: reachable.map((bot) => bot.id) } : { botId: reachable[0]!.id }),
          what: `담당이 이어서 할 때를 in_hours 뒤 일정으로 넣음. 그때 허브가 담당을 깨움${several ? `. 담당이 여럿이라 bot_id에 그 일을 할 담당을 적어야 함: ${reachable.map((bot) => `${bot.name}(${bot.id})`).join(", ")}` : ""}`,
        });
      }
      if (silent.length || area === "owner") {
        const first = silent.find((item) => item.bot.id === woken?.bot_id)?.bot ?? workers.find((bot) => bot.id === gone) ?? silent[0]?.bot ?? workers[0];
        // With several owners cut off, the one that is offered is the one to call.
        if (gone && first && !first.outside && !first.muted) gone = first.id;
        const slotId = woken?.bot_id === first?.id ? woken?.id : undefined;
        if (first && !first.outside) {
          offers.push({
            act: "reconnect", taskId: task.id, botId: first.id, slotId,
            what: `${first.name}의 연결을 다시 청함(끄거나 재시작하지 않음)${slotId ? ". 말이 오면 놓친 일정을 다시 깨움" : ""}`,
          });
        }
      }
      // A recurring duty stays with its bot: changing that is the person's.
      if (!series.has(task.id) && (silent.length || area === "owner")) {
        const tried = deps.corrections.history(task.id).some((row) => row.act === "reconnect" && row.state === "failed");
        const long = silent.some((item) => item.since < iso(nowMs - LONG_SILENT_MS));
        if (!silent.length || long || soon || tried) {
          const from = silent.length ? silent.map((item) => item.bot) : workers;
          offers.push({
            act: "reassign", taskId: task.id, fromIds: silent.length ? from.map((bot) => bot.id) : undefined,
            what: `${from.length ? `${from.map((bot) => bot.name).join(", ")}이(가) 맡은 몫을` : "이 업무를"} 다른 봇에게 넘기고 message로 일을 알려 줌${workers.length > from.length ? ". 다른 담당은 그대로 둠" : ""}`,
          });
        }
      }
      out.push({
        key: `task:${task.id}`, area, title: text(task.title, 120), rank, fingerprint: `${lastWord}|${open.length}${woken ? `|woken ${woken.id}` : ""}`, again: 24, seen,
        offers, why, news: said.at(-1)?.at, trouble: woken !== undefined,
        quiet: silent.map((item) => item.bot.id),
        unattended: area === "owner" || (silent.length > 0 && silent.length === workers.length),
        gone,
        // While a reconnection is being watched, somebody is on it.
        pressing: soon && silent.length > 0 && !deps.corrections.history(task.id).some((row) => row.state === "watching"),
        // What ran out today is as pressing as what runs out next.
        dueAt: [task.due_at, next?.scheduled_at].filter((at): at is string => Boolean(at) && at! > iso(nowMs - DAY_MS)).sort()[0], ...(soon ? { within: SOON_HOURS } : silent.length ? { within: SILENT_HOURS } : {}),
        records: () => ({
          made_by: task.auto_created === 1 ? "허브봇" : "대표님",
          ...(silent.length ? { unanswered: silent.flatMap((item) => item.messages.slice(-2)).map((row) => ({ ...messageView(row, 120, 0), to: deps.peerLabel(row.to_id ?? "") })) } : {}),
          task_id: task.id, title: text(task.title, 140), about: text(task.description, 300), status: task.status,
          owners: owners.map((id) => ({ bot_id: id, name: deps.peerLabel(id), online: bots.get(id)?.online ?? false })),
          due: task.due_at ? localTime(task.due_at) : null,
          slots: open.slice(0, 4).map((slot) => ({ at: localTime(slot.scheduled_at), title: text(slot.title, 100), status: slot.status, bot: deps.peerLabel(slot.bot_id), changed_at: localTime(slot.updated_at) })),
          owner_said: said.slice(-4).map((word) => ({ at: localTime(word.at), text: both(word.text, 200, 200) })),
          log: updates.slice(-4).map((entry) => ({ at: localTime(entry.at ?? ""), by: deps.peerLabel(entry.by ?? ""), text: text(entry.text, 240) })),
          room: task.room_id ? (db.query("SELECT * FROM messages WHERE room_id = ? ORDER BY id DESC LIMIT 3").all(task.room_id) as MessageRow[])
            .reverse().map((row) => messageView(row)) : [],
          ledger: latestLedger(owners.filter((id) => id !== deps.hubBotId), task.id, 3).map(ledgerView),
          // The same work sometimes goes on under another task.
          owner_next_slots: slots.filter((slot) => slot.task_id !== task.id && owners.includes(slot.bot_id) && slot.scheduled_at > now).slice(0, 4)
            .map((slot) => ({ at: localTime(slot.scheduled_at), title: text(slot.title, 100), task_id: slot.task_id })),
          waits_for_decision: (db.query("SELECT title, created_at FROM human_approvals WHERE status = 'pending' ORDER BY id DESC LIMIT 30").all() as
            Array<{ title: string; created_at: string }>).filter((row) => overlap(words(task.title), row.title) > 0).slice(0, 2)
            .map((row) => ({ at: localTime(row.created_at), title: text(row.title, 120) })),
        }),
      });
    }
    return out;
  }

  /** Rows closest to the subject first. One shared word is often chance, so a caller may ask for more. */
  function nearest<T>(subject: string, rows: T[], get: (row: T) => string, limit: number, atLeast = 1): T[] {
    const topic = words(subject);
    return rows.map((row) => ({ row, hits: overlap(topic, get(row)) })).filter((item) => item.hits >= atLeast)
      .sort((a, b) => b.hits - a.hits).slice(0, limit).map((item) => item.row);
  }

  /** How things stand by now: an old text may speak of work that is long done. */
  function sinceThen(subject: string, sinceIso: string, untilIso: string, limit: number, ledgerId = 0): Record<string, unknown> {
    const named = [...subject.matchAll(/(\S*\s?)#(\d{1,9})/gu)].filter((match) => !/(이슈|issue|pr|메시지|message|카드|승인|일정|slot|schedule)\s?$/iu.test(match[1]!)).map((match) => Number(match[2]));
    const slotIds = [...subject.matchAll(/(?:일정|slot|schedule)\s*#?(\d{1,9})/giu)].map((match) => Number(match[1]));
    const tasks = db.query("SELECT id, title, status, updated_at FROM tasks ORDER BY id DESC LIMIT 400").all() as Array<{ id: number; title: string; status: string; updated_at: string }>;
    const byId = named.slice(0, 6).flatMap((id) => tasks.find((task) => task.id === id)
      ?? (db.query("SELECT id, title, status, updated_at FROM tasks WHERE id = ?").all(id) as typeof tasks));
    const about = [...new Set([...byId, ...nearest(subject, tasks, (task) => task.title, limit, 2)])].slice(0, limit + 1);
    const done = db.query(
      "SELECT id, bot_id, title, details, updated_at FROM bot_schedules WHERE status = 'done' AND updated_at > ? AND updated_at <= ? ORDER BY id DESC LIMIT 200",
    ).all(sinceIso, untilIso) as Array<{ id: number; bot_id: string; title: string; details: string; updated_at: string }>;
    const newer = db.query(
      "SELECT * FROM shared_states WHERE superseded_by IS NULL AND poison_flagged = 0 AND id != ? AND updated_at > ? AND updated_at <= ? ORDER BY id DESC LIMIT 300",
    ).all(ledgerId, sinceIso, untilIso) as LedgerRow[];
    const gone = slotIds.filter((id) => !db.query("SELECT 1 FROM bot_schedules WHERE id = ?").get(id));
    const out = {
      tasks_now: about.map((task) => ({ task_id: task.id, title: text(task.title, 90), status: task.status, changed_at: localTime(task.updated_at) })),
      done_slots: nearest(subject, done, (row) => `${row.title} ${row.details}`, limit, 2)
        .map((row) => ({ at: localTime(row.updated_at), bot: deps.peerLabel(row.bot_id), title: text(row.title, 90), result: both(row.details, 60, 180) })),
      later_records: nearest(subject, newer, (row) => `${row.topic} ${row.summary}`, limit, 2)
        .map((row) => ({ at: localTime(row.updated_at), by: deps.peerLabel(row.bot_id), topic: text(row.topic, 80), status: row.status, summary: text(row.summary, 180) })),
      deleted_slots: gone,
    };
    return Object.fromEntries(Object.entries(out).filter(([, list]) => list.length > 0));
  }

  /** The last things these bots told HubBot, whatever they were about. */
  function lastWords(botIds: string[], sinceIso: string, untilIso: string, limit: number): Array<Record<string, unknown>> {
    if (!botIds.length) return [];
    return (db.query(
      `SELECT * FROM messages WHERE from_id IN (${marks(botIds)}) AND to_id = ? AND sent_at > ? AND sent_at <= ? ORDER BY id DESC LIMIT 40`,
    ).all(...botIds, deps.hubBotId, sinceIso, untilIso) as MessageRow[])
      .filter((row) => row.text?.trim() && !deps.isNoise(row.from_id, row.text)).slice(0, limit).reverse().map((row) => messageView(row, 140, 200));
  }

  /** What HubBot and the asker did after a decision, closest to the subject first. */
  function followed(subject: string, sinceIso: string, untilIso: string, askerId: string): Record<string, unknown> {
    const own = [deps.hubBotId, askerId];
    const messages = db.query(
      `SELECT * FROM messages WHERE from_id IN (?, ?) AND sent_at > ? AND sent_at <= ? ORDER BY id LIMIT 600`,
    ).all(...own, sinceIso, untilIso) as MessageRow[];
    const said = messages.filter((row) => row.text?.trim() && !deps.isNoise(row.from_id, row.text));
    const toBots = said.filter((row) => row.to_id && row.to_id !== deps.hubBotId && !deps.isHuman(row.to_id));
    const toPerson = said.filter((row) => row.to_id && deps.isHuman(row.to_id));
    const answers = db.query("SELECT * FROM messages WHERE to_id = ? AND from_id != ? AND sent_at > ? AND sent_at <= ? ORDER BY id DESC LIMIT 400")
      .all(deps.hubBotId, askerId, sinceIso, untilIso) as MessageRow[];
    const fromBots = answers.filter((row) => row.text?.trim() && !deps.isHuman(row.from_id) && !deps.isNoise(row.from_id, row.text));
    const sent = nearest(subject, toBots, (row) => row.text, 3);
    const byTime = (a: MessageRow, b: MessageRow) => a.id - b.id;
    return {
      sent_to_bots: sent.sort(byTime).map((row) => ({ ...messageView(row), to: deps.peerLabel(row.to_id ?? "") })),
      bots_answered: nearest(subject, fromBots, (row) => row.text, 3, 2).sort(byTime).map((row) => messageView(row, 140, 200)),
      last_words_of_these_bots: lastWords([...new Set(sent.map((row) => row.to_id!))], sinceIso, untilIso, 2),
      told_person: nearest(subject, toPerson, (row) => row.text, 3).sort(byTime).map((row) => messageView(row, 220, 160)),
      ...sinceThen(subject, sinceIso, untilIso, 3),
    };
  }

  function openKeys(prefix: string): Set<string> {
    return new Set((db.query("SELECT key FROM org_review_cases WHERE key LIKE ? AND state IN ('waiting', 'problem', 'person')").all(`${prefix}%`) as
      Array<{ key: string }>).map((row) => row.key));
  }

  /** A yes that nothing followed is the costliest gap: the person believes it is running. */
  function approvalSignals(nowMs: number): Signal[] {
    const rows = db.query(
      `SELECT id, requester_id, title, summary, decision_note, selected_option, decided_at FROM human_approvals
        WHERE status = 'approved' AND decided_at BETWEEN ? AND ? AND vault_lease_meta_json IS NULL ORDER BY id DESC LIMIT 100`,
    ).all(iso(nowMs - EVENT_FOLLOW_MS), iso(nowMs - EVENT_SETTLE_MS)) as Array<{
      id: number; requester_id: string; title: string; summary: string; decision_note: string | null; selected_option: string | null; decided_at: string;
    }>;
    const known = openKeys("approval:");
    const cards = db.query("SELECT id, room_id, text, sent_at FROM messages WHERE from_id = ? AND sent_at > ? AND text LIKE '%실행 전 확인이 필요합니다%' ORDER BY id")
      .all(deps.hubBotId, iso(nowMs - EVENT_FOLLOW_MS)) as MessageRow[];
    const answered = db.query("SELECT 1 FROM messages WHERE from_id = ? AND room_id = ? AND id > ? AND (text LIKE '%확인된 %건%' OR text LIKE '%취소했습니다%') LIMIT 1");
    return rows.flatMap((row): Signal[] => {
      if (row.decided_at < iso(nowMs - EVENT_LOOKBACK_MS) && !known.has(`approval:${row.id}`)) return [];
      const own = row.requester_id === deps.hubBotId;
      if (!own) {
        // The asker carries its own approval out. Silence since then is the signal.
        const spoke = db.query("SELECT 1 FROM messages WHERE from_id = ? AND sent_at > ? LIMIT 1").get(row.requester_id, row.decided_at);
        if (spoke || Date.parse(row.decided_at) > nowMs - 2 * HOUR_MS) return [];
      }
      return [{
        key: `approval:${row.id}`, area: "promise", title: text(row.title, 120), rank: 1, fingerprint: row.decided_at, again: "never",
        seen: [own ? "대표님이 승인함. 그 뒤 실제로 실행됐는지 확인할 차례" : "승인된 뒤 요청한 봇이 아무 말이 없음"],
        // The person already said yes. A second card that nobody pressed stops the work without a sound.
        ...(cards.some((card) => card.sent_at > row.decided_at && card.sent_at < iso(nowMs - EVENT_SETTLE_MS) && overlap(words(row.title), card.text) > 1
          && !answered.get(deps.hubBotId, card.room_id, card.id)) ? { hint: "승인하신 뒤에 뜬 실행 확인 카드가 아직 눌리지 않은 것으로 보임. 그 카드가 이 승인의 것인지, 일이 실제로 나갔는지 확인" } : {}),
        records: () => ({
          title: text(row.title, 160), asked_by: deps.peerLabel(row.requester_id), summary: text(row.summary, 420),
          chosen: text(row.selected_option ?? row.decision_note, 200), approved_at: localTime(row.decided_at),
          after: followed(`${row.title} ${row.selected_option ?? ""} ${row.summary}`, row.decided_at, iso(nowMs), row.requester_id),
        }),
      }];
    });
  }

  /** What a person asked for, and whether it ever came to a conclusion. */
  function requestSignals(nowMs: number): Signal[] {
    const rows = db.query(
      `SELECT * FROM messages WHERE sent_at BETWEEN ? AND ? AND COALESCE(from_kind, '') != 'system' AND room_id IS NOT NULL
          AND (from_id = 'dashboard' OR from_id IN (SELECT id FROM peers WHERE LOWER(COALESCE(role, '')) = 'human'))
        ORDER BY id DESC LIMIT 600`,
    ).all(iso(nowMs - EVENT_FOLLOW_MS), iso(nowMs - HOUR_MS)) as MessageRow[];
    const out: Signal[] = [];
    const hubRoom = `direct:${deps.hubBotId}`;
    const known = openKeys("request:");
    for (const ask of rows) {
      if (ask.sent_at < iso(nowMs - DAY_MS) && !known.has(`request:${ask.id}`)) continue;
      if (!ask.text?.trim() || continuesRequest(ask.text)) continue;
      const room = ask.room_id!;
      const later = db.query("SELECT * FROM messages WHERE room_id = ? AND id > ? ORDER BY id LIMIT 60").all(room, ask.id) as MessageRow[];
      if (room !== hubRoom && room.startsWith("direct:")) {
        // A bot's own room: only silence is HubBot's business.
        const botId = room.slice("direct:".length);
        if (later.some((row) => row.from_id === botId) || Date.parse(ask.sent_at) > nowMs - 2 * HOUR_MS) continue;
        out.push({
          key: `request:${ask.id}`, area: "promise", title: text(ask.text, 100), rank: 2, fingerprint: String(ask.id), again: "never",
          seen: [`대표님 말씀에 ${deps.peerLabel(botId)}의 답이 2시간 넘게 없음`],
          records: () => ({ asked_at: localTime(ask.sent_at), ask: text(ask.text, 300), room_bot: { bot_id: botId, name: deps.peerLabel(botId) } }),
        });
        continue;
      }
      if (room !== hubRoom && ask.to_id !== deps.hubBotId) continue;
      const nextAsk = later.find((row) => deps.isHuman(row.from_id) && !continuesRequest(row.text ?? ""));
      const own = later.filter((row) => row.from_id === deps.hubBotId && row.text?.trim() && !deps.isNoise(row.from_id, row.text));
      const before = own.filter((row) => !nextAsk || row.id < nextAsk.id);
      const people = later.filter((row) => deps.isHuman(row.from_id) && (!nextAsk || row.id <= nextAsk.id)).slice(0, 4);
      // "That one is done" from the person closes the task it is about.
      const open = db.query("SELECT id, title, auto_created FROM tasks WHERE status IN ('queued', 'in_progress') AND created_at < ? ORDER BY id DESC LIMIT 100")
        .all(ask.sent_at) as Array<{ id: number; title: string; auto_created: number | null }>;
      const openTasks = [ask.text, before.map((row) => row.text.slice(0, 300)).join(" ")].flatMap((subject) => nearest(subject, open, (task) => task.title, 2, 2));
      // The next request is about something else, so its words are no grounds here.
      const personWords = [ask, ...people.filter((row) => row.id !== nextAsk?.id)].map((row) => row.text ?? "");
      const live = db.query("SELECT 1 FROM bot_schedules WHERE task_id = ?1 AND status != 'done' AND scheduled_at > ?2 UNION SELECT 1 FROM bot_schedule_series WHERE task_id = ?1 AND active = 1 LIMIT 1");
      out.push({
        key: `request:${ask.id}`, area: "promise", title: text(ask.text, 100), rank: own.length ? 4 : 2, fingerprint: String(ask.id), again: "never",
        offers: [...new Map(openTasks.map((task) => [task.id, task])).values()].filter((task) => !live.get(task.id, iso(nowMs))).slice(0, 3).map((task): CorrectionOffer => ({
          act: "close_task", taskId: task.id, words: personWords,
          what: `대표님이 끝났다고 직접 말씀하신 업무 “${text(task.title, 80)}”을 ${task.auto_created === 1 ? "완료로" : "확인 대기로"} 바꿈`,
        })),
        seen: [own.length ? "대표님 요청. 끝까지 처리되고 결론이 났는지 확인할 차례" : "대표님 요청에 허브봇의 답이 없음"],
        records: () => ({
          asked_at: localTime(ask.sent_at), ask: text(ask.text, 300),
          answers: [...new Set([...before.slice(0, 2), ...before.slice(-3)])].map((row) => messageView(row, 260, 220)),
          person_said_next: people.map((row) => messageView(row, 120, 0)),
          after: followed(`${ask.text} ${before[0]?.text.slice(0, 200) ?? ""}`, ask.sent_at, iso(nowMs), deps.hubBotId),
        }),
      });
    }
    return out;
  }

  /** Group rooms: talk that never became work, and agreements without an owner or a date. */
  function roomSignals(nowMs: number, bots: Map<string, OrgReviewBot>): Signal[] {
    const reports = new Set(deps.reportRoomIds());
    const rooms = db.query(
      `SELECT r.id, r.name, r.members_json, r.created_at,
              (SELECT MAX(id) FROM messages m WHERE m.room_id = r.id) AS last_id,
              (SELECT MAX(sent_at) FROM messages m WHERE m.room_id = r.id) AS last_at
         FROM chat_rooms r WHERE r.id LIKE 'grp:%' AND r.deleted = 0 AND COALESCE(r.status, 'active') = 'active'`,
    ).all() as Array<{ id: string; name: string; members_json: string; created_at: string; last_id: number | null; last_at: string | null }>;
    return rooms.flatMap((room): Signal[] => {
      const lastAt = Date.parse(room.last_at ?? room.created_at);
      if (reports.has(room.id) || nowMs - lastAt < ROOM_QUIET_MS || nowMs - lastAt > ROOM_LOOKBACK_MS) return [];
      const tasks = db.query("SELECT id, title, status FROM tasks WHERE parent_room_id = ?1 OR room_id = ?1 OR source_room_id = ?1 ORDER BY id DESC LIMIT 8")
        .all(room.id) as Array<{ id: number; title: string; status: string }>;
      const members = idList(room.members_json);
      const workers = members.filter((id) => bots.has(id));
      const talk = db.query("SELECT * FROM messages WHERE room_id = ? AND COALESCE(from_kind, '') != 'system' ORDER BY id DESC LIMIT 10").all(room.id) as MessageRow[];
      const seen: string[] = [];
      if (!workers.length) seen.push("방에 일할 봇이 없음");
      if (!tasks.length) seen.push("방에 연결된 업무가 하나도 없음");
      if (new Set(talk.map((row) => row.from_id)).size > 1) seen.push("여럿이 이야기한 뒤 조용해짐. 정한 일에 담당과 날짜가 있는지 확인할 차례");
      if (!seen.length) return [];
      return [{
        key: `room:${room.id}`, area: "owner", title: text(room.name || room.id, 100), rank: workers.length && tasks.length ? 6 : 2,
        fingerprint: `${room.last_id ?? 0}|${tasks.length}|${workers.length}`, onChange: true, again: 24, seen,
        records: () => ({
          room: text(room.name, 100), created_at: localTime(room.created_at), members: members.map((id) => deps.isHuman(id) ? "대표님" : deps.peerLabel(id)),
          tasks: tasks.map((task) => ({ task_id: task.id, title: text(task.title, 100), status: task.status })),
          talk: talk.reverse().map((row) => messageView(row)),
          open_tasks_on_subject: openTasksAbout(`${room.name} ${talk.at(-1)?.text.slice(0, 200) ?? ""}`),
          asked_for_it: askedFor(room.name, room.created_at),
        }),
      }];
    });
  }

  function openTasksAbout(subject: string): Array<Record<string, unknown>> {
    const topic = words(subject);
    return (db.query("SELECT id, title, description, assignees_json FROM tasks WHERE status != 'done' ORDER BY id DESC LIMIT 100").all() as TaskRow[])
      .map((task) => ({ task, hits: overlap(topic, `${task.title} ${task.description}`) })).filter((item) => item.hits > 0)
      .sort((a, b) => b.hits - a.hits).slice(0, 3)
      .map(({ task }) => ({ task_id: task.id, title: text(task.title, 100), owners: idList(task.assignees_json).map(deps.peerLabel) }));
  }

  /** The person's words around the time a room was made. */
  function askedFor(subject: string, at: string): string[] {
    const ms = Date.parse(at);
    const rows = db.query(
      `SELECT text FROM messages WHERE to_id = ? AND sent_at BETWEEN ? AND ?
          AND (from_id = 'dashboard' OR from_id IN (SELECT id FROM peers WHERE LOWER(COALESCE(role, '')) = 'human')) ORDER BY id DESC LIMIT 20`,
    ).all(deps.hubBotId, iso(ms - HOUR_MS), iso(ms + HOUR_MS)) as Array<{ text: string }>;
    const topic = words(subject);
    return rows.filter((row) => overlap(topic, row.text) > 0).slice(0, 2).map((row) => text(row.text, 200));
  }

  /** Things that fail again and again, and routines that run without use. */
  function failureSignals(nowMs: number): Signal[] {
    const out: Signal[] = [];
    const routines = db.query(
      `SELECT r.id, r.title, r.prompt, r.schedule_kind, r.interval_minutes, r.notify_policy, COUNT(*) AS runs,
              SUM(u.status = 'error') AS errors, SUM(u.status = 'silent') AS silent, AVG(u.total_tokens) AS tokens
         FROM hubbot_routines r JOIN hubbot_routine_runs u ON u.routine_id = r.id AND u.started_at >= ?
        WHERE r.enabled = 1 GROUP BY r.id HAVING runs >= 5`,
    ).all(nowMs - ROUTINE_LOOKBACK_MS) as Array<{
      id: number; title: string; prompt: string; schedule_kind: string; interval_minutes: number; notify_policy: string;
      runs: number; errors: number; silent: number; tokens: number | null;
    }>;
    for (const row of routines) {
      const seen: string[] = [];
      if (row.errors / row.runs >= 0.4) seen.push(`최근 5일 ${row.runs}번 중 ${row.errors}번 실패함`);
      if (row.runs >= 20 && row.silent / row.runs >= 0.95) seen.push(`최근 5일 ${row.runs}번 돌았는데 알린 것이 거의 없음`);
      if (!seen.length) continue;
      out.push({
        key: `routine:${row.id}`, area: "failure", title: `루틴 · ${text(row.title, 100)}`, rank: 3,
        fingerprint: `${Math.round((row.errors / row.runs) * 5)}`, again: 7 * 24, seen,
        records: () => ({
          routine: text(row.title, 120), does: text(row.prompt, 500), every: row.schedule_kind === "interval" ? `${row.interval_minutes}분마다` : row.schedule_kind,
          runs: row.runs, errors: row.errors, silent: row.silent, average_tokens: row.tokens === null ? null : Math.round(row.tokens),
          last_errors: (db.query("SELECT summary, finished_at FROM hubbot_routine_runs WHERE routine_id = ? AND status = 'error' ORDER BY id DESC LIMIT 3")
            .all(row.id) as Array<{ summary: string; finished_at: number }>).map((run) => ({ at: localTime(iso(run.finished_at)), text: text(run.summary, 200) })),
        }),
      });
    }
    const incidents = db.query("SELECT target_key, title, opened_at, opened_by FROM hub_open_incidents WHERE state = 'open' AND opened_at <= ? AND title NOT IN (SELECT incident FROM org_review_cases) ORDER BY opened_at DESC LIMIT 10")
      .all(iso(nowMs - INCIDENT_AGE_MS)) as Array<{ target_key: string; title: string; opened_at: string; opened_by: string }>;
    for (const row of incidents) {
      // The task of that slot is a case of its own, with more to go on.
      const slot = db.query("SELECT s.* FROM bot_schedules s JOIN tasks t ON t.id = s.task_id WHERE s.id = ? AND t.status IN ('queued', 'in_progress')")
        .get(Number(STALLED_SLOT_RE.exec(row.title)?.[1] ?? 0)) as SlotRow | null;
      if (slot && sleptThrough(slot, nowMs)) continue;
      out.push({
        key: `incident:${row.target_key}`, area: "failure", title: text(row.title, 120), rank: 3, fingerprint: row.opened_at, again: 72,
        seen: [`장애가 ${localTime(row.opened_at)}부터 풀리지 않음. 대표님께는 그때 이미 알림`],
        records: () => ({
          incident: text(row.title, 160), opened_at: localTime(row.opened_at), opened_by: deps.peerLabel(row.opened_by),
          ...followed(row.title, iso(Math.max(Date.parse(row.opened_at), nowMs - EVENT_LOOKBACK_MS)), iso(nowMs), row.opened_by),
        }),
      });
    }
    const defects = db.query(
      `SELECT id, source, tool_name, summary, occurrences, updated_at FROM hubbot_defect_reports
        WHERE status != 'resolved' AND occurrences >= 3 AND updated_at >= ? ORDER BY occurrences DESC LIMIT 5`,
    ).all(iso(nowMs - DEFECT_FRESH_MS)) as Array<{ id: number; source: string; tool_name: string; summary: string; occurrences: number; updated_at: string }>;
    for (const row of defects) {
      out.push({
        key: `defect:${row.id}`, area: "failure", title: text(row.summary, 120), rank: 4, fingerprint: String(Math.floor(Math.log2(row.occurrences))),
        again: 7 * 24, seen: [`같은 오류가 ${row.occurrences}번 되풀이됨`],
        records: () => ({ error: text(row.summary, 300), where: row.tool_name || row.source, times: row.occurrences, last_at: localTime(row.updated_at) }),
      });
    }
    return out;
  }

  /** Records that say "in progress" but nobody touched for days. One case per bot, so it gets one question. */
  function ledgerSignals(nowMs: number, bots: Map<string, OrgReviewBot>): Signal[] {
    const rows = db.query(
      `SELECT * FROM shared_states WHERE superseded_by IS NULL AND poison_flagged = 0 AND status IN ('in_progress', 'blocked')
          AND schedule_id IS NULL AND updated_at BETWEEN ? AND ? ORDER BY updated_at DESC LIMIT 200`,
    ).all(iso(nowMs - LEDGER_LOOKBACK_MS), iso(nowMs - LEDGER_STALE_MS)) as LedgerRow[];
    const byBot = new Map<string, LedgerRow[]>();
    for (const row of rows) if (bots.has(row.bot_id)) byBot.set(row.bot_id, [...(byBot.get(row.bot_id) ?? []), row]);
    return [...byBot].map(([botId, list]): Signal => ({
      key: `ledger:${botId}`, area: "record", title: `${deps.peerLabel(botId)}의 오래된 진행 기록 ${list.length}건`, rank: 7,
      fingerprint: String(list[0]!.id), again: 72, seen: [`진행 중이라고 적힌 채 사흘 넘게 갱신이 없는 기록 ${list.length}건`],
      records: () => ({ owner: { bot_id: botId, name: deps.peerLabel(botId), online: bots.get(botId)?.online ?? false }, 
        rows: list.slice(0, 6).map((row) => ({
          ...ledgerView(row), since_then: sinceThen(`${row.topic} ${row.summary} ${row.next_action}`, row.updated_at, iso(nowMs), 2, row.id),
        })),
        last_words: lastWords([botId], iso(nowMs - LEDGER_STALE_MS), iso(nowMs), 3),
      }),
    }));
  }

  /** One bot carrying much more than the others. */
  function loadSignals(bots: Map<string, OrgReviewBot>): Signal[] {
    const byBot = new Map<string, TaskRow[]>();
    for (const task of db.query("SELECT * FROM tasks WHERE status IN ('queued', 'in_progress') ORDER BY id").all() as TaskRow[]) {
      for (const id of idList(task.assignees_json)) if (bots.has(id)) byBot.set(id, [...(byBot.get(id) ?? []), task]);
    }
    const nextSlot = db.query("SELECT title, scheduled_at FROM bot_schedules WHERE task_id = ? AND status != 'done' ORDER BY scheduled_at LIMIT 1");
    return [...byBot].filter(([, tasks]) => tasks.length >= HEAVY_LOAD).map(([botId, tasks]): Signal => ({
      key: `load:${botId}`, area: "owner", title: `${deps.peerLabel(botId)}에게 몰린 일 ${tasks.length}건`, rank: 6,
      fingerprint: String(tasks.length), onChange: true, again: 72, seen: [`열린 업무 ${tasks.length}건을 혼자 맡고 있음`],
      records: () => ({
        owner: { bot_id: botId, name: deps.peerLabel(botId), online: bots.get(botId)?.online ?? false },
        tasks: tasks.slice(0, 12).map((task) => {
          const slot = nextSlot.get(task.id) as { title: string; scheduled_at: string } | null;
          return {
            task_id: task.id, title: text(task.title, 100), due: task.due_at ? localTime(task.due_at) : null,
            next_slot: slot ? { at: localTime(slot.scheduled_at), title: text(slot.title, 80) } : null,
          };
        }),
      }),
    }));
  }

  // -- Cases that are due --------------------------------------------------

  /** What the bot replied to this case's messages, oldest first. Only a quote counts as an answer. */
  function answersTo(row: Pick<CaseRow, "bot_id" | "message_id" | "message_ids">): MessageRow[] {
    const ids = [...new Set([row.message_id, ...parseList(row.message_ids).map(Number)])].filter((id): id is number => Number.isSafeInteger(id));
    if (!row.message_id || !ids.length) return [];
    return (db.query(
      `SELECT * FROM messages WHERE from_id = ? AND id > ? AND reply_to_id IN (${marks(ids)}) AND COALESCE(reply_to_inferred, 0) = 0
        ORDER BY id DESC LIMIT 3`,
    ).all(row.bot_id, Math.min(...ids), ...ids) as MessageRow[]).reverse();
  }

  /** What the bot wrote to HubBot without a quote. It may be about something else. */
  function saidSince(row: CaseRow): MessageRow[] {
    if (!row.message_id) return [];
    return (db.query("SELECT * FROM messages WHERE from_id = ? AND id > ? AND to_id = ? AND (reply_to_id IS NULL OR COALESCE(reply_to_inferred, 0) = 1) ORDER BY id DESC LIMIT 2")
      .all(row.bot_id, row.message_id, deps.hubBotId) as MessageRow[]).reverse();
  }

  function isDue(row: CaseRow, nowMs: number): boolean {
    if (row.next_at && row.next_at <= iso(nowMs)) return true;
    if (row.pending) {
      const from = (deps.nextBriefingAt() ?? Number.POSITIVE_INFINITY) - BRIEFING_RECHECK_MS;
      return nowMs >= from && row.looked_at < iso(from);
    }
    if (row.state !== "problem" || !row.message_id) return false;
    // A quoted answer is read soon, not only at the planned time.
    const last = answersTo(row).at(-1);
    return last !== undefined && last.sent_at > row.looked_at && last.sent_at <= iso(nowMs - ANSWER_SETTLE_MS);
  }

  /** A finished task or a deleted room needs no opinion. */
  function subjectGone(row: CaseRow): boolean {
    const [kind, ...rest] = row.key.split(":");
    const id = rest.join(":");
    if (kind === "task") {
      const task = db.query("SELECT status FROM tasks WHERE id = ?").get(Number(id)) as { status: string } | null;
      return !task || task.status === "done" || task.status === "review";
    }
    if (kind === "room") return !db.query("SELECT 1 FROM chat_rooms WHERE id = ? AND deleted = 0 AND COALESCE(status, 'active') = 'active'").get(id);
    if (kind === "incident") return !db.query("SELECT 1 FROM hub_open_incidents WHERE target_key = ? AND state = 'open'").get(id);
    if (kind === "routine") return !db.query("SELECT 1 FROM hubbot_routines WHERE id = ? AND enabled = 1").get(Number(id));
    return false;
  }

  /** `wanted`: cases to read even when the code sees nothing wrong with them, with the reason. */
  function collect(nowMs: number, wanted: Map<string, string> = new Map()): Signal[] {
    const bots = new Map(deps.listBots().map((bot) => [bot.id, bot]));
    const signals = [
      ...taskSignals(nowMs, bots, wanted), ...approvalSignals(nowMs), ...requestSignals(nowMs),
      ...roomSignals(nowMs, bots), ...failureSignals(nowMs), ...loadSignals(bots), ...ledgerSignals(nowMs, bots),
    ];
    const known = new Set(signals.map((signal) => signal.key));
    return [...signals, ...[...wanted].filter(([key]) => !known.has(key) && !key.startsWith("task:")).map(([key, why]) => wantedSignal(key, why))];
  }

  function wantedSignal(key: string, why: string): Signal {
    const row = getCase(key);
    const area = row?.area ?? (key.startsWith("incident:") || key.startsWith("routine:") ? "failure" : key.startsWith("room:") ? "owner" : "promise");
    return { key, area, title: row?.title || titleOf(key), rank: 3, fingerprint: row?.fingerprint ?? "", again: "never", seen: [why], why, records: () => ({}) };
  }

  /** What a person would call this. */
  function titleOf(key: string): string {
    const [kind, ...rest] = key.split(":");
    const id = rest.join(":");
    const [sql, value] = kind === "approval" ? ["SELECT title AS name FROM human_approvals WHERE id = ?", Number(id)] : kind === "request" ? ["SELECT text AS name FROM messages WHERE id = ?", Number(id)]
      : kind === "room" ? ["SELECT name FROM chat_rooms WHERE id = ?", id] : kind === "routine" ? ["SELECT title AS name FROM hubbot_routines WHERE id = ?", Number(id)]
      : ["SELECT title AS name FROM hub_open_incidents WHERE target_key = ? ORDER BY opened_at DESC LIMIT 1", id];
    return text((db.query(sql as string).get(value as string) as { name: string } | null)?.name, 100) || key;
  }

  /** The signals to read now, most pressing first. Also settles cases whose subject is over. */
  function due(signals: Signal[], nowMs: number): Array<{ signal: Signal; row: CaseRow | null }> {
    const now = iso(nowMs);
    const bySignal = new Map(signals.map((signal) => [signal.key, signal]));
    const out: Array<{ signal: Signal; row: CaseRow | null }> = [];
    const rows = new Map((db.query("SELECT * FROM org_review_cases WHERE state != 'closed'").all() as CaseRow[]).map((row) => [row.key, row]));
    for (const row of rows.values()) {
      const over = subjectGone(row);
      if (over || answersTo(row).length > 0 || saidSince(row).length > 0) clearIncident(row, over ? "맡은 일이 끝나 닫습니다." : "다시 답이 왔습니다.");
      if (over) {
        settle(row, nowMs, true);
        rows.delete(row.key);
        continue;
      }
      if (bySignal.has(row.key) || !isDue(row, nowMs)) continue;
      if (row.state === "problem" || row.state === "person") {
        // The sign is gone, but the bot may only have said "checking". HubBot reads what came of it.
        out.push({ signal: quietSignal(row), row });
      } else if (row.state === "fixed") {
        saveCase(row.key, { ...row, state: "closed", next_at: "" });
      } else {
        // It was fine or waiting, and the sign went away by itself.
        db.run("DELETE FROM org_review_cases WHERE key = ?", [row.key]);
      }
    }
    for (const signal of signals) {
      const row = rows.get(signal.key) ?? getCase(signal.key);
      if (!row) {
        out.push({ signal, row: null });
        continue;
      }
      if (row.state === "closed") {
        if (signal.again !== "never" && row.fingerprint !== signal.fingerprint) out.push({ signal, row });
        continue;
      }
      const gap = row.state === "fine" ? NEWS_FINE_GAP_MS : NEWS_GAP_MS;
      const news = signal.news !== undefined && row.looked_at !== "" && signal.news > row.looked_at
        && signal.news <= iso(nowMs - ANSWER_SETTLE_MS) && row.looked_at < iso(nowMs - gap);
      // A step slept through is new trouble, also for work that was fine or put right a while ago.
      const trouble = signal.trouble === true && (row.state === "fine" || row.state === "fixed") && row.fingerprint !== signal.fingerprint;
      if (!isDue(row, nowMs) && !news && !trouble) continue;
      if (row.state === "fine" && signal.onChange && row.fingerprint === signal.fingerprint) {
        saveCase(row.key, { ...row, next_at: iso(nowMs + DAY_MS), looked_at: now });
        continue;
      }
      out.push({ signal, row });
    }
    const weight = (item: { signal: Signal; row: CaseRow | null }) =>
      (item.row && (item.row.state === "problem" || item.row.state === "person") ? 0 : 10) + item.signal.rank;
    return out.sort((a, b) => weight(a) - weight(b));
  }

  function quietSignal(row: CaseRow): Signal {
    const taskId = row.key.startsWith("task:") ? Number(row.key.slice(5)) : null;
    return {
      key: row.key, area: row.area, title: row.title, rank: 1, fingerprint: row.fingerprint, again: 24,
      seen: ["처음 보였던 신호는 지금 없음. 정말 해결됐는지 확인할 차례"], over: true,
      records: () => ({ ledger: latestLedger(row.bot_id ? [row.bot_id] : [], taskId, 3).map(ledgerView) }),
    };
  }

  function build(item: { signal: Signal; row: CaseRow | null }): Case {
    const { signal, row } = item;
    const before = row && (row.state === "problem" || row.state === "person" || row.state === "fixed" || row.state === "closed") && row.summary ? {
      state: row.state === "fixed" || row.state === "closed" ? "고쳐진 것으로 봤음" : row.state === "person" ? "대표님께 여쭙기로 함" : "고치는 중",
      found_at: localTime(row.opened_at), cause: row.cause, done_when: row.done_when,
      ...(row.message_id ? {
        wrote_to: deps.peerLabel(row.bot_id), wrote_at: localTime(row.asked_at), message: row.message, tries: row.tries,
        answers: answersTo(row).map((answer) => messageView(answer, 200, 360)),
        said_since_without_quote: saidSince(row).map((answer) => messageView(answer, 160, 160)),
      } : {}),
    } : null;
    const offers = deps.corrections.allowed(signal.offers ?? [], Date.now());
    const taskId = signal.key.startsWith("task:") ? Number(signal.key.slice(5)) : null;
    const corrected = taskId === null ? [] : deps.corrections.history(taskId).map((past) => ({
      at: localTime(past.at), did: CORRECTION_LABEL[past.act], ...(past.act === "reassign" ? { to: deps.peerLabel(past.bot_id) } : {}),
      result: past.state === "held" ? `유지됨: ${past.outcome}` : past.state === "watching" ? "지켜보는 중" : past.by_person ? `대표님이 되돌리심: ${past.outcome}` : `안 풀림: ${past.outcome}`,
    }));
    const payload = {
      key: signal.key, area: AREA_LABEL[signal.area], title: signal.title, seen: signal.seen, ...signal.records(),
      ...(before ? { before } : {}),
      ...(corrected.length ? { corrected } : {}),
      ...(offers.length ? { can_fix: offers.map((offer) => ({ act: offer.act, task_id: offer.taskId, ...(offer.slotId ? { slot_id: offer.slotId } : {}), does: offer.what })) } : {}),
    };
    return { signal, row, payload, text: JSON.stringify(payload), offers };
  }

  /** The hub at a glance: who does what, and how much each one carries. */
  function overview(nowMs: number, reading: string[]): Record<string, unknown> {
    const load = new Map<string, number>();
    for (const row of db.query("SELECT assignees_json FROM tasks WHERE status IN ('queued', 'in_progress')").all() as Array<{ assignees_json: string }>) {
      for (const id of idList(row.assignees_json)) load.set(id, (load.get(id) ?? 0) + 1);
    }
    const zone = deps.timeZone();
    return {
      now: localTime(iso(nowMs)), time_zone: zone,
      bots: deps.listBots().filter((bot) => bot.online && !bot.muted).slice(0, 40)
        .map((bot) => ({ bot_id: bot.id, name: bot.name, ...(silence(bot.id, nowMs) ? { silent: true } : {}), does: text(bot.does, 90), open_tasks: load.get(bot.id) ?? 0 })),
      // One matter often shows in several places. It is raised once.
      already_raised: (db.query("SELECT * FROM org_review_cases WHERE state IN ('problem', 'person') ORDER BY opened_at DESC LIMIT 20").all() as CaseRow[])
        .filter((row) => !reading.includes(row.key)).map((row) => ({ key: row.key, title: clip(row.title, 80), summary: clip(row.summary, 140) })),
    };
  }

  // -- Answers -------------------------------------------------------------

  function parse(item: Case, raw: unknown): Verdict | null {
    if (!raw || typeof raw !== "object") return null;
    const row = raw as Record<string, unknown>;
    if (typeof row.key !== "string" || row.key.trim() !== item.signal.key) return null;
    const { verdict, act } = row;
    if (verdict !== "fine" && verdict !== "waiting" && verdict !== "problem") return null;
    const line = (value: unknown, max: number) => text(typeof value === "string" ? value : "", max);
    const quote = typeof row.quote === "string" ? row.quote.replace(/\s+/g, " ").trim() : "";
    // The case holds one offer of a kind. A number left out is no doubt about which, a wrong one is.
    const same = (id: unknown, of: number | undefined) => id === undefined || id === null || of === undefined || Number(id) === of;
    const botId = typeof row.bot_id === "string" ? row.bot_id.trim() : "";
    const found = verdict !== "problem" ? null : item.offers.find((one) => one.act === act && same(row.task_id, one.taskId) && same(row.slot_id, one.slotId)
      // Finishing or resuming rests on the words of whoever may say so, never on HubBot's own.
      && (one.words === undefined || saysSo(one.words.map((word) => deps.redact(word)), quote, one.act === "close_task"))) ?? null;
    // Whose step it is cannot be told from the task when several share it.
    const offer = found?.owners ? (found.owners.includes(botId) ? { ...found, botId } : null) : found;
    // Without good grounds nothing is changed, and nobody is troubled either: it is read again later.
    const groundless = !offer && CORRECTION_ACTS.includes(act as CorrectionAct) && !(row.message && row.bot_id);
    return {
      verdict: verdict === "problem" && groundless ? "waiting" : verdict,
      hours: typeof row.check_after_hours === "number" && Number.isFinite(row.check_after_hours) ? row.check_after_hours : null,
      stage: line(row.stage, 40), cause: line(row.cause, 240),
      // A correction nobody offered falls back to asking its owner, or else the person.
      act: offer ? offer.act : act === "ask_bot" || act === "tell" ? act
        : CORRECTION_ACTS.includes(act as CorrectionAct) && row.message && row.bot_id ? "ask_bot" : "decide",
      offer, quote: text(quote, 120),
      inHours: typeof row.in_hours === "number" && Number.isFinite(row.in_hours) ? Math.min(168, Math.max(0.5, row.in_hours)) : 2,
      botId,
      message: line(row.message, 600), doneWhen: line(row.done_when, 160), summary: line(row.summary, 200),
      // The payload is JSON, so compare with its own escapes undone by a round trip.
      quoted: quote.length >= 4 && item.text.includes(JSON.stringify(quote).slice(1, -1)),
    };
  }

  function hoursFrom(nowMs: number, hours: number | null, fallback: number, most = 168): string {
    return iso(nowMs + Math.min(most, Math.max(1, hours ?? fallback)) * HOUR_MS);
  }

  function counts(nowMs: number): { today: number; open: number; busy: Set<string> } {
    const open = db.query("SELECT bot_id, message_id, message_ids, asked_at FROM org_review_cases WHERE state = 'problem' AND message_id IS NOT NULL").all() as
      Array<Pick<CaseRow, "bot_id" | "message_id" | "message_ids" | "asked_at">>;
    const busy = open.filter((row) => row.asked_at > iso(nowMs - REPLY_WAIT_MS) && !answersTo(row).some((answer) => answer.id > row.message_id!)).map((row) => row.bot_id);
    const today = Number((db.query("SELECT COALESCE(SUM(messages), 0) AS n FROM org_review_looks WHERE at >= ?").get(iso(nowMs - DAY_MS)) as { n: number }).n);
    return { today, open: open.length, busy: new Set(busy) };
  }

  function clearIncident(row: CaseRow, why: string): void {
    if (!row.incident) return;
    deps.setIncident(row.incident, why, false);
    row.incident = "";
    saveCase(row.key, row);
  }

  /** Ends a case. A problem that is over is worth one line, anything else is not. */
  function settle(row: CaseRow, nowMs: number, over = false): void {
    clearIncident(row, "일이 풀려 닫습니다.");
    deps.onSettled?.(row.key);
    if (row.state === "fixed" || (row.state !== "problem" && row.state !== "person")) {
      if (row.state === "fixed") saveCase(row.key, { ...row, state: "closed", next_at: "" });
      else db.run("DELETE FROM org_review_cases WHERE key = ?", [row.key]);
      return;
    }
    // Once more in a week: a fix that nobody looks at again tends to slip back.
    saveCase(row.key, { ...row, state: over ? "closed" : "fixed", fixed_at: iso(nowMs), next_at: over ? "" : iso(nowMs + SETTLE_CHECK_MS), waits: 0, pending: "" });
    // Solved before anybody heard of it.
    if (!row.told_at && !row.message_id) return;
    deps.queueBriefing({
      key: `case:${row.key}`, decision: false, botId: row.bot_id || null, title: `고쳐짐: ${clip(row.title, 100)}`,
      summary: clip(`${row.summary} → ${row.message_id ? `${deps.peerLabel(row.bot_id)}에게 맡겨 ` : ""}해결된 것을 확인했습니다.`, 240),
    });
  }

  function tell(item: Case, answer: Verdict, base: Partial<CaseRow>, nowMs: number, decision: boolean, note = ""): void {
    const { signal, row } = item;
    // A fix that slipped back is news, however recently it was told.
    const recent = Boolean(base.told_at !== "" && row?.told_at && row.told_at > iso(nowMs - TOLD_AGAIN_MS));
    saveCase(signal.key, {
      area: signal.area, title: signal.title, state: "person", bot_id: row?.message_id ? row.bot_id : answer.botId, ...base,
      next_at: hoursFrom(nowMs, Math.max(PERSON_CHECK_HOURS, answer.hours ?? 48), 48),
      pending: recent ? "" : clip(`${answer.summary}${note ? ` ${note}` : ""}`, 240), decision: decision ? 1 : 0,
    });
    if (decision && !recent && answer.studied && tellNow(signal, nowMs)) return;
    // Without a daily briefing there is nothing to wait for.
    if (deps.nextBriefingAt() === null) queuePending(nowMs, Number.MAX_SAFE_INTEGER);
  }

  /** The next briefing would come too late for this one. At night it waits for the morning. */
  function tellNow(signal: Signal, nowMs: number): boolean {
    const briefingAt = deps.nextBriefingAt();
    if (deps.cases?.mode !== "act" || !deps.askNow || briefingAt === null || !signal.dueAt || signal.dueAt >= iso(briefingAt)) return false;
    const row = getCase(signal.key)!;
    const hour = Number(localTime(iso(nowMs)).slice(11, 13));
    if (hour < ASK_FROM_HOUR || hour >= ASK_UNTIL_HOUR) {
      const hours = (ASK_FROM_HOUR - hour + 24) % 24;
      saveCase(row.key, { ...row, next_at: iso(nowMs + hours * HOUR_MS - Number(localTime(iso(nowMs)).slice(14, 16)) * MINUTE_MS) });
      return true;
    }
    if (deps.cases.askedNow(iso(nowMs - DAY_MS)) >= MAX_ASKED_NOW_PER_DAY || !deps.askNow({ key: row.key, botId: row.bot_id || null, dueAt: signal.dueAt, title: clip(row.title, 100), summary: row.pending })) return false;
    deps.cases.noteAsked(row.title);
    saveCase(row.key, { ...row, pending: "", told_at: iso(nowMs) });
    return true;
  }

  /** Chooses what the coming briefing says: decisions first, promises and work before old records. */
  function queuePending(nowMs: number, max: number): void {
    const already = Number((db.query("SELECT COUNT(*) AS n FROM org_review_cases WHERE told_at > ?").get(iso(nowMs - DAY_MS / 2)) as { n: number }).n);
    const rows = db.query(
      `SELECT * FROM org_review_cases WHERE pending != '' AND state = 'person'
        ORDER BY decision DESC, CASE area WHEN 'promise' THEN 0 WHEN 'owner' THEN 1 WHEN 'progress' THEN 1 WHEN 'failure' THEN 2 ELSE 3 END, opened_at LIMIT ?`,
    ).all(deps.asksEveryDecision?.() ? -1 : Math.max(0, max - already)) as CaseRow[];
    let room = Math.max(0, max - already);
    for (const row of rows) {
      if (!(row.decision === 1 && deps.asksEveryDecision?.()) && room-- <= 0) continue;
      deps.queueBriefing({
        key: `case:${row.key}`, decision: row.decision === 1, botId: row.bot_id || null,
        title: `${row.decision === 1 ? "결정 필요" : "살펴볼 일"}: ${clip(row.title, 100)}`, summary: row.pending,
      });
      saveCase(row.key, { ...row, pending: "", told_at: iso(nowMs) });
    }
  }

  /** Puts the records right by itself. `person`: somebody has to decide first. `later`: not possible right now. */
  async function correct(item: Case, answer: Verdict, nowMs: number): Promise<"done" | "person" | "later"> {
    const { offer } = answer;
    if (!offer || !answer.summary || !answer.cause || !answer.quoted) return "later";
    const move = offer.act === "reassign";
    if (move) {
      const next = deps.corrections.successors().find((bot) => bot.id === answer.botId);
      if (!next || !answer.message || silence(next.id, nowMs)) return "person";
    }
    // A new owner starts on the whole task, and a slot wakes its bot: so all of that text is judged.
    if (offer.act === "book_check" && !answer.message) return "later";
    if (offer.act !== "close_task" && offer.act !== "reconnect") {
      const task = db.query("SELECT title, description FROM tasks WHERE id = ?").get(offer.taskId) as Pick<TaskRow, "title" | "description"> | null;
      const slots = (db.query("SELECT id, title, why, details FROM bot_schedules WHERE task_id = ? AND status != 'done'").all(offer.taskId) as SlotRow[])
        .filter((slot) => move || slot.id === offer.slotId);
      const all = [task?.title, task?.description, ...slots.flatMap((slot) => [slot.title, slot.why, slot.details]), answer.message, move ? answer.doneWhen : answer.cause].filter(Boolean).join("\n");
      if (!task || deps.redact(all) !== all) return "person";
      const clear = await deps.mayGoAhead(`${CORRECTION_LABEL[offer.act]}: ${clip(task.title, 120)}`, all).catch(() => null);
      // No answer is not a no. It is tried again, but not for ever.
      if (clear === null) return (item.row?.waits ?? 0) + 1 < MAX_UNJUDGED ? "later" : "person";
      if (!clear) return "person";
    }
    const about = move ? db.query("SELECT title, description, due_at FROM tasks WHERE id = ?").get(offer.taskId) as Pick<TaskRow, "title" | "description" | "due_at"> : null;
    const done = deps.corrections.run(item.signal.key, {
      offer, botId: answer.botId, quote: answer.quote, reason: clip(answer.cause, 120),
      at: iso(nowMs + answer.inHours * HOUR_MS),
      message: about ? [
        `${ORG_REVIEW_MESSAGE_PREFIX} 업무 #${offer.taskId} “${clip(about.title, 80)}”을 이어서 맡아 주세요.`, answer.message,
        about.description ? `내용: ${clip(about.description, 600)}` : "", about.due_at ? `기한: ${localTime(about.due_at)}` : "",
        answer.doneWhen ? `끝난 기준: ${answer.doneWhen}` : "", WITHIN_LIMITS,
      ].filter(Boolean).join("\n") : answer.message,
    }, nowMs);
    return done ? "done" : "later";
  }

  /** The records are right again. Whether they stay right is looked at by code. */
  function corrected(item: Pick<Case, "signal" | "row">, answer: Pick<Verdict, "stage" | "cause" | "summary" | "doneWhen">, nowMs: number): void {
    const { signal, row } = item;
    const wasProblem = row !== null && (row.state === "problem" || row.state === "person");
    saveCase(signal.key, {
      area: signal.area, title: signal.title, fingerprint: signal.fingerprint, looked_at: iso(nowMs), state: "problem", waits: 0,
      stage: answer.stage, cause: answer.cause, summary: answer.summary, done_when: answer.doneWhen, pending: "", decision: 0,
      opened_at: wasProblem ? row.opened_at : iso(nowMs), fixed_at: "",
      // The check of the correction comes first. This is only the net below it.
      next_at: iso(nowMs + 30 * HOUR_MS),
    });
  }

  /**
   * Work whose every owner is cut off: that much the code knows for sure, and
   * calling a bot back harms nothing. So it happens at once, without an LLM call
   * and outside its limits. If the bot does not come, the case is read.
   */
  function calledBack({ signal, row }: { signal: Signal; row: CaseRow | null }, nowMs: number): boolean {
    if (!signal.gone) return false;
    const [offer] = deps.corrections.allowed((signal.offers ?? []).filter((one) => one.act === "reconnect" && one.botId === signal.gone), nowMs);
    const name = deps.peerLabel(signal.gone);
    if (offer && deps.corrections.run(signal.key, { offer, botId: signal.gone, quote: "", reason: "맡은 봇의 연결이 끊겨 있음", at: iso(nowMs), message: "" }, nowMs)) {
      corrected({ signal, row }, { stage: "", cause: `${name}의 연결이 끊겨 있음`, summary: `${name}의 연결이 끊겨 다시 연결을 청했습니다.`, doneWhen: "다시 연결되어 답이 옴" }, nowMs);
      return true;
    }
    if (!deps.corrections.reconnecting(signal.gone)) return false;
    // Called back for other work already. What comes of it holds for this too.
    saveCase(signal.key, { ...looked({ signal, row }, nowMs), next_at: iso(nowMs + CALLED_BACK_HOURS * HOUR_MS) });
    return true;
  }

  /** Looks whether earlier corrections held, and brings back what did not. No LLM call. */
  function checkCorrections(nowMs: number): void {
    for (const past of deps.corrections.check(nowMs)) {
      const row = getCase(past.case_key);
      if (!row) continue;
      if (past.state === "held") {
        if (row.state === "problem") settle(row, nowMs);
      } else if (past.by_person) {
        // The person knows better. Nothing to add.
        saveCase(row.key, { ...row, state: "closed", next_at: "", pending: "" });
      } else {
        saveCase(row.key, { ...row, state: "problem", fixed_at: "", next_at: iso(nowMs) });
        notBefore = Math.min(notBefore, nowMs);
      }
    }
  }

  /** Returns true when a message went out. */
  function apply(item: Case, answer: Verdict, nowMs: number, sent: number): boolean {
    const { signal, row } = item;
    const now = iso(nowMs);
    const looked = { area: signal.area, title: signal.title, fingerprint: signal.fingerprint, looked_at: now };
    const wasProblem = row !== null && (row.state === "problem" || row.state === "person");

    if (answer.verdict === "fine") {
      if (row && (wasProblem || row.state === "fixed")) settle({ ...row, ...looked }, nowMs);
      else saveCase(signal.key, { ...looked, state: "fine", next_at: signal.again === "never" ? "" : iso(nowMs + signal.again * HOUR_MS), waits: 0 });
      return false;
    }
    if (answer.verdict === "waiting") {
      const waits = (row?.waits ?? 0) + 1;
      if (waits < MAX_WAITS || !answer.summary) {
        const state = wasProblem ? row!.state : "waiting";
        // Somebody is on it by now, so there is nothing to ask a person.
        saveCase(signal.key, { ...looked, state, waits, pending: "", next_at: hoursFrom(nowMs, answer.hours, 12, signal.within) });
        return false;
      }
      tell(item, answer, { ...looked, waits: 0, opened_at: row?.opened_at || now, summary: answer.summary, cause: answer.cause }, nowMs, false,
        `${waits}번 다시 봐도 그대로입니다.`);
      return false;
    }

    // A problem must say what it is and rest on the records.
    if (!answer.summary || !answer.cause || !answer.quoted) {
      saveCase(signal.key, { ...looked, state: wasProblem ? row!.state : "waiting", waits: (row?.waits ?? 0) + 1, next_at: hoursFrom(nowMs, null, 6) });
      return false;
    }
    const slipped = row !== null && (row.state === "fixed" || row.state === "closed");
    const tries = slipped ? 0 : row?.tries ?? 0;
    const slips = (row?.slips ?? 0) + (slipped ? 1 : 0);
    const found = {
      ...looked, waits: 0, tries, slips, stage: answer.stage, cause: answer.cause, summary: answer.summary, done_when: answer.doneWhen,
      opened_at: wasProblem ? row!.opened_at : now, ...(slipped ? { fixed_at: "", told_at: "", message_id: null } : {}),
    };
    if (answer.act !== "ask_bot" || slips > 1) {
      // A correction that could not be made is a question for the person. Its
      // summary may speak as if it had been, so the question is worded here.
      const { offer } = answer;
      const next = offer?.act === "reassign" ? deps.corrections.successors().find((bot) => bot.id === answer.botId) : undefined;
      const ask = offer ? `${text(answer.cause, 140)} ${next ? `${next.name}에게 넘길까요?` : `${CORRECTION_LABEL[offer.act]}, 할까요?`} 아직 바꾸지 않았습니다.` : "";
      tell(item, ask ? { ...answer, summary: ask } : answer, found, nowMs, answer.act !== "tell" || slips > 1,
        slipped ? "고쳤던 일이 다시 나타났습니다." : "");
      return false;
    }
    if (tries >= MAX_TRIES) {
      const silent = row !== null && row.message_id !== null && !answersTo(row).length && !saidSince(row).length;
      if (silent && nowMs - Date.parse(row.asked_at) < REPLY_WAIT_MS) {
        saveCase(signal.key, { ...found, state: "problem", next_at: iso(Date.parse(row.asked_at) + REPLY_WAIT_MS) });
        return false;
      }
      if (silent && signal.key.startsWith("task:")
        && deps.listBots().some((bot) => bot.id === row.bot_id && bot.online && !bot.muted && !bot.working)) {
        // Online, and silent to every message: that is an outage, and outages do not wait for the briefing.
        const incident = `${deps.peerLabel(row.bot_id)} · 업무 #${signal.key.slice(5)}`;
        // One outage is enough: the wake-up may have rung for the same silence already.
        const rung = (db.query("SELECT id FROM bot_schedules WHERE task_id = ? AND bot_id = ? AND status = 'pending'").all(Number(signal.key.slice(5)), row.bot_id) as Array<{ id: number }>)
          .some((slot) => db.query("SELECT 1 FROM hub_open_incidents WHERE state = 'open' AND title = ?").get(`일정 #${slot.id} 멈춤`) !== null);
        if (!row.incident && !rung) deps.setIncident(incident, `${tries}번 말을 걸었지만 답이 없습니다: ${clip(signal.title, 80)}`, true);
        saveCase(signal.key, { ...found, state: "problem", incident: rung ? row.incident : incident, next_at: hoursFrom(nowMs, null, 12) });
        return false;
      }
      tell(item, answer, found, nowMs, true, `허브봇이 ${tries}번 풀어 보려 했지만 그대로입니다. 어떻게 할지 정해 주세요.`);
      return false;
    }
    const bot = deps.listBots().find((candidate) => candidate.id === answer.botId);
    const { today, open, busy } = counts(nowMs);
    const room = sent < MAX_ASKS_PER_LOOK && today < MAX_ASKS_PER_DAY && (wasProblem || open < MAX_OPEN_FIXES);
    if (!bot || !bot.online || bot.muted || !answer.message) {
      // Nobody fits, so a person should know. An owner that is away is not a decision.
      tell(item, answer, found, nowMs, false, bot && !bot.online ? `${bot.name}의 연결이 끊겨 있어 맡기지 못했습니다.`
        : bot?.muted ? `${bot.name}의 알림이 꺼져 있어 말을 걸지 않았습니다.` : "맡길 만한 봇을 찾지 못했습니다.");
      return false;
    }
    if (!room || busy.has(bot.id) || bot.working) {
      // Found, but its turn comes later.
      saveCase(signal.key, { ...found, state: wasProblem ? row!.state : "waiting", next_at: iso(nowMs + HOUR_MS) });
      return false;
    }
    const messageId = deps.sendToBot(bot.id, [
      `${ORG_REVIEW_MESSAGE_PREFIX} ${clip(signal.title, 80)}`,
      answer.message,
      answer.doneWhen ? `끝난 기준: ${answer.doneWhen}` : "",
      WITHIN_LIMITS,
    ].filter(Boolean).join("\n"));
    if (messageId === null) {
      saveCase(signal.key, { ...found, state: wasProblem ? row!.state : "waiting", next_at: iso(nowMs + HOUR_MS) });
      return false;
    }
    saveCase(signal.key, {
      ...found, state: "problem", tries: tries + 1, bot_id: bot.id, message_id: messageId, asked_at: now,
      message_ids: JSON.stringify([...parseList(row?.message_ids), messageId].slice(-10)), message: answer.message,
      next_at: hoursFrom(nowMs, answer.hours, 6),
    });
    return true;
  }

  // -- Looking into a case ---------------------------------------------------

  /** A first guess that is worth a closer look before anything follows from it. */
  function needsStudy(item: Case, first: Verdict): boolean {
    // Asking a bot to tidy its own old notes harms nothing.
    if (!deps.cases || deps.cases.mode === "off" || item.signal.key.startsWith("ledger:")) return false;
    return first.verdict === "problem" || item.signal.within !== undefined || item.signal.hint !== undefined;
  }

  const lineOf = (signal: Signal): string => `${signal.fingerprint}|${signal.news ?? ""}`;

  /** Looked into a short while ago, and nothing moved since. */
  function justStudied(signal: Signal, nowMs: number): CaseNote | null {
    const last = deps.cases?.lastNote(signal.key) ?? null;
    return last && last.mode === deps.cases!.mode && last.line === lineOf(signal) && last.at > iso(nowMs - (signal.pressing ? SOON_HOURS : SILENT_HOURS) * HOUR_MS) ? last : null;
  }

  function study(item: Case, source: CaseSource, first: Verdict | null, others: string[]): Promise<CaseFinding> {
    const { signal, payload } = item;
    return deps.cases!.investigate({
      key: signal.key, source, others,
      what: [
        first ? `한 번 훑어본 짐작: ${first.summary || first.cause || "없음"} (판단 ${first.verdict}${first.verdict === "problem" ? `, 하려는 일 ${first.act}` : ""}). 짐작이 맞는지, 그 일이 맞는 방법인지 확인.` : "",
        source === "follow" ? "맡은 일을 이어서 봄. 끝난 기준이 이루어졌는지, 아니면 다음에 무엇을 할지." : "", signal.why ?? "", signal.hint ?? "",
        signal.pressing ? "기한이 하루 안인데 담당이 답이 없으므로 기다린다는 결론은 낼 수 없음." : "",
      ].filter(Boolean).join(" "),
      seen: signal.seen.filter((line) => line !== signal.why),
      canFix: item.offers.map((offer) => `${offer.act}: ${offer.what}`),
      // These kinds have no reader of their own.
      ...(/^(load|defect):/.test(signal.key) ? { records: JSON.stringify(payload) } : {}),
    });
  }

  /**
   * Takes a conclusion through the checks of the review's own answers. What a
   * reader gets wrong however much it reads is settled here, by code.
   */
  function weigh(item: Case, finding: CaseFinding): { answer: Verdict; guard: string } | null {
    const found = finding.conclusion;
    if (!found) return null;
    const { signal, row, offers } = item;
    const quotes = found.evidence.map((one) => one.quote);
    const offerOf = (act: string) => offers.find((one) => one.act === act);
    const grounds = (act: string) => {
      const allowed = offerOf(act)?.words?.map((word) => deps.redact(word));
      return (allowed ? quotes.find((quote) => saysSo(allowed, quote, act === "close_task")) : quotes[0]) ?? "";
    };
    const as = (patch: Record<string, unknown>, guard = ""): { answer: Verdict; guard: string } => {
      const act = String(patch.act ?? found.act);
      const answer = { ...parse(item, { ...found, key: signal.key, quote: grounds(act), ...patch })!, quoted: quotes.length > 0, studied: true };
      const untilDue = signal.dueAt ? Math.max(SOON_HOURS, (Date.parse(signal.dueAt) - Date.now()) / HOUR_MS + 0.5) : Number.POSITIVE_INFINITY;
      return { answer: { ...answer, hours: Math.min(answer.hours ?? (answer.verdict === "waiting" ? 12 : 6), untilDue) }, guard };
    };
    const quiet = signal.quiet ?? [];
    const name = (id: string) => deps.listBots().find((bot) => bot.id === id)?.name ?? "";
    // These two rest on what the code itself saw: a bot that says nothing.
    const sure = (made: { answer: Verdict; guard: string }) => ({ ...made, answer: { ...made.answer, quoted: true } });
    const reconnect = (guard: string) => sure(as({
      verdict: "problem", act: "reconnect", cause: found.cause || "허브봇이 말을 걸었지만 담당이 아무 말이 없음", summary: found.summary || "담당 봇의 답이 없어 다시 연결합니다.", bot_id: "",
    }, guard));
    const silentAsk = (guard: string) => sure(as({
      verdict: "problem", act: "decide", cause: found.cause || "담당이 답이 없음",
      summary: `${clip(quiet.map(name).filter(Boolean).join(", ") || "담당 봇", 60)}의 답이 없는데 ${signal.dueAt ? `${localTime(signal.dueAt).slice(5)}까지인` : "기한이 가까운"} 일이 있습니다. 그 봇이 도는 컴퓨터를 봐 주시겠어요?`,
    }, guard));

    if (found.verdict !== "problem") {
      if (signal.pressing) return offerOf("reconnect") ? reconnect("기한이 가까운데 담당이 조용해 기다리지 않음: 먼저 다시 연결") : silentAsk("기한이 가까운데 담당이 조용해 기다리지 않음: 여쭘");
      const fixedAt = [row?.asked_at ?? "", ...(signal.key.startsWith("task:") ? deps.corrections.history(Number(signal.key.slice(5))).map((past) => past.at) : [])].sort().at(-1)!;
      // What was true before the fix does not show that the fix worked.
      if (found.verdict === "fine" && (row?.state === "problem" || row?.state === "person") && fixedAt && deps.cases!.newest(found.evidence) <= fixedAt)
        return as({ verdict: "waiting", check_after_hours: SOON_HOURS }, "고친 뒤에 나온 증거가 없어 아직 닫지 않음");
      return as({});
    }
    if (found.act === "none") return as({ verdict: "waiting" }, "할 일을 고르지 않아 기다림으로 봄");
    // First the way that costs nobody anything. What is left is asked after it failed.
    if (quiet.length && offerOf("reconnect") && (found.act === "decide" || found.act === "tell" || (found.act === "ask_bot" && quiet.includes(found.bot_id)))) return reconnect("여쭙거나 또 묻기 전에 먼저 다시 연결");
    if (found.act === "ask_bot" && silence(found.bot_id, Date.now())) return signal.pressing ? silentAsk("조용한 봇에게 또 묻지 않고 여쭘") : as({ act: "tell" }, "조용한 봇에게 또 묻지 않음");
    if (found.act === "ask_bot") {
      // A card the person has not pressed is not a yes, and throwing something away is theirs to say.
      const unpressed = signal.hint !== undefined && /카드/.test(`${found.cause} ${found.summary}`);
      const discards = /(폐기|삭제|제거)\s*(해|하여|하고|하시고)\s*(주|줘|달라|두)|지워\s*(주|줘|달라)/u.test(found.message);
      if (unpressed || discards) {
        const to = name(found.bot_id);
        return as({ act: "decide", summary: `${clip(found.cause || found.summary, 140)} ${to ? `${to}에게` : "담당 봇에게"} ${unpressed ? "전할까요?" : "지우라고 할까요?"}` },
          unpressed ? "누르지 않으신 확인 카드를 봇에게 바로 전하지 않고 여쭘" : "지우라는 말은 대표님이 정하실 일이라 여쭘");
      }
    }
    if ((found.act === "close_task" || found.act === "resume_slot") && !grounds(found.act)) return as({ verdict: "waiting", check_after_hours: SOON_HOURS }, "끝났거나 풀렸다는 말이 기록에 없음");
    // A login or a computer cannot be seen from the records, so work that needs one is handed over only by the person.
    const fits = found.needs === "" && finding.botsRead.has(found.bot_id) && deps.corrections.successors().some((bot) => bot.id === found.bot_id) && !silence(found.bot_id, Date.now());
    if (found.act === "reassign" && !(offerOf("reassign") && fits)) {
      const next = name(found.bot_id);
      return as({ act: "decide", summary: `${clip(found.cause || found.summary, 140)} ${next ? `${next}에게 넘길까요?` : "다른 봇에게 넘길까요?"}${found.needs ? ` 필요한 것: ${clip(found.needs, 60)}` : ""}` },
        offerOf("reassign") ? "넘길 봇의 로그인·권한을 코드로 확인할 수 없어 여쭘" : "지금 스스로 넘길 수 없는 일이라 여쭘");
    }
    if (found.act === "decide" && !/[?？]\s*$/u.test(found.summary)) return as({ summary: `${clip(found.summary, 180)} 어떻게 할까요?` });
    return as({}, quotes.length ? "" : "근거로 든 말이 기록에 없음");
  }

  function noteCase(item: Case, source: CaseSource, first: Verdict | null, finding: CaseFinding | null, final: { answer: Verdict; guard: string } | null): void {
    if (!finding) return;
    const found = finding.conclusion;
    const hours = final?.answer.hours ?? 6;
    deps.cases!.write({
      key: item.signal.key, title: clip(item.signal.title, 120), source, line: lineOf(item.signal),
      first_verdict: first?.verdict ?? "", first_act: first?.verdict === "problem" ? first.act : "", first_summary: first?.summary ?? "",
      ...(found ? {
        verdict: found.verdict, act: found.act, bot_id: found.bot_id, cause: found.cause, summary: found.summary, message: found.message, done_when: found.done_when,
        checked: found.checked, missing: found.missing, evidence_json: JSON.stringify(found.evidence),
      } : {}),
      final_verdict: final?.answer.verdict ?? "", final_act: final?.answer.verdict === "problem" ? final.answer.act : "", guard: final?.guard ?? "",
      next_at: final && final.answer.verdict !== "fine" ? iso(Date.now() + hours * HOUR_MS) : "",
      rounds: finding.rounds, input_tokens: finding.input, cached_tokens: finding.cached, output_tokens: finding.output, seconds: finding.seconds, error: finding.error ?? "",
    });
  }

  /** What HubBot put right by itself since yesterday, so that a wrong one can be taken back. */
  function queueCorrected(since: string): void {
    const rows = deps.corrections.since(since);
    const made = rows.filter((row) => row.at > since && row.state !== "failed" && row.state !== "undone");
    const back = rows.filter((row) => row.state === "failed" || row.state === "undone");
    if (!made.length && !back.length) return;
    const line = (row: CorrectionRow) => `${clip(row.title, 40)}(${CORRECTION_LABEL[row.act]}${row.act === "reassign" ? `, ${deps.peerLabel(row.bot_id)}` : ""})`;
    const list = (all: CorrectionRow[]) => `${all.slice(0, 5).map(line).join(", ")}${all.length > 5 ? ` 외 ${all.length - 5}건` : ""}`;
    deps.queueBriefing({
      key: "corrected", decision: false, botId: null, title: `허브봇이 직접 바로잡은 일 ${made.length}건`,
      summary: clip([made.length ? `${list(made)}.` : "", back.length ? `다시 어긋나 다른 방법을 찾는 일: ${list(back)}.` : ""].filter(Boolean).join(" "), 400),
    });
  }

  /** One line on how the organization stands. Quiet when nothing is open and nothing happened. */
  function queueHealth(nowMs: number): void {
    const since = iso(nowMs - DAY_MS);
    const rows = db.query("SELECT * FROM org_review_cases WHERE opened_at != ''").all() as CaseRow[];
    const open = rows.filter((row) => row.state === "problem" || row.state === "person");
    const found = rows.filter((row) => row.opened_at >= since).length;
    const fixed = rows.filter((row) => row.fixed_at >= since).length;
    queueCorrected(since);
    if (!open.length && !found && !fixed) return;
    const areas = (Object.keys(AREA_LABEL) as OrgArea[])
      .map((area) => ({ area, count: open.filter((row) => row.area === area).length })).filter((item) => item.count > 0)
      .map((item) => `${AREA_LABEL[item.area]} ${item.count}건`);
    const working = open.filter((row) => row.state === "problem");
    const later = open.filter((row) => row.pending).length;
    deps.queueBriefing({
      key: "health", decision: false, botId: null, title: "조직 점검",
      summary: clip([
        `지난 하루 새로 찾은 문제 ${found}건, 고친 것을 확인한 문제 ${fixed}건.`,
        areas.length ? `남은 문제: ${areas.join(", ")}.` : "남은 문제 없음.",
        working.length ? `봇에게 맡겨 고치는 중: ${working.slice(0, 3).map((row) => clip(row.title, 30)).join(", ")}${working.length > 3 ? ` 외 ${working.length - 3}건` : ""}.` : "",
        later ? `덜 급한 ${later}건은 다음 브리핑에서 여쭙니다.` : "",
      ].filter(Boolean).join(" "), 240),
    });
  }

  function prepareBriefing(nowMs: number): void {
    queuePending(nowMs, MAX_TOLD_PER_BRIEFING);
    queueHealth(nowMs);
  }

  // -- The look ------------------------------------------------------------

  function lastLookAt(): number {
    const row = db.query("SELECT at FROM org_review_looks WHERE ok = 1 ORDER BY id DESC LIMIT 1").get() as { at: string } | null;
    return row ? Date.parse(row.at) : 0;
  }

  /** What this look did so far, and the limits it has to keep. */
  type Look = { id: number; sent: number; fixes: number };

  /** Written before anything goes out, and counted with each message: a restart must not lift the limits. */
  function openLook(startMs: number, cases: number, answer: OrgReviewAnswer | null): Look {
    const id = Number(db.run(
      "INSERT INTO org_review_looks (at, ok, cases, problems, messages, input_tokens, output_tokens, duration_ms) VALUES (?, ?, ?, 0, 0, ?, ?, ?)",
      [iso(Date.now()), answer ? 1 : 0, cases, answer?.inputTokens ?? null, answer?.outputTokens ?? null, Date.now() - startMs],
    ).lastInsertRowid);
    return { id, sent: 0, fixes: 0 };
  }

  const looked = (item: Pick<Case, "signal" | "row">, nowMs: number) => ({
    state: "waiting" as CaseState, ...(item.row ?? {}), area: item.signal.area, title: item.signal.title, fingerprint: item.signal.fingerprint, looked_at: iso(nowMs),
  });

  async function carryOut(item: Case, verdict: Verdict, look: Look): Promise<void> {
    const nowMs = Date.now();
    const outcome = !verdict.offer ? "person" : look.fixes < MAX_FIXES_PER_LOOK ? await correct(item, verdict, nowMs) : "later";
    if (outcome === "done") {
      look.fixes += 1;
      corrected(item, verdict, nowMs);
      db.run("UPDATE org_review_looks SET problems = problems + 1, fixes = fixes + 1 WHERE id = ?", [look.id]);
      return;
    }
    if (outcome === "later") {
      // The records moved while HubBot was reading, or this look did enough.
      saveCase(item.signal.key, { ...looked(item, nowMs), next_at: iso(nowMs + HOUR_MS), waits: (item.row?.waits ?? 0) + 1 });
      return;
    }
    const went = apply(item, verdict, nowMs, look.sent);
    if (went) look.sent += 1;
    db.run("UPDATE org_review_looks SET problems = problems + ?, messages = messages + ? WHERE id = ?", [verdict.verdict === "problem" ? 1 : 0, went ? 1 : 0, look.id]);
  }

  /** Reads one case closely and follows the conclusion. */
  async function takeOn(item: Case, source: CaseSource, first: Verdict | null, look: Look, others: string[], wanted: Map<string, string>): Promise<void> {
    const { key } = item.signal;
    const startMs = Date.now();
    const finding = await study(item, source, first, others);
    // Reading took minutes. The records are looked at once more before anything follows.
    const signal = collect(Date.now(), wanted).find((one) => one.key === key);
    const moved = (!signal && !item.signal.over) || (signal?.news ?? "") > iso(startMs) || (item.row !== null && subjectGone(item.row));
    // The closer look says itself when to look again, at the latest when the work is due.
    const fresh = signal ? build({ signal: { ...signal, within: undefined }, row: item.row }) : item;
    let final = weigh(fresh, finding);
    if (moved && final) final = { answer: { ...final.answer, verdict: "waiting", offer: null, hours: 1 }, guard: "조사하는 동안 기록이 바뀌어 다시 봄" };
    else if (final) final = await cleared(fresh, final);
    noteCase(fresh, source, first, finding, final);
    if (final) others.push(`${key} “${clip(item.signal.title, 60)}”: ${final.answer.verdict}. ${final.answer.summary}`);
    if (moved) saveCase(key, { ...looked(item, Date.now()), next_at: iso(Date.now() + ANSWER_SETTLE_MS) });
    else if (final) await carryOut(fresh, final.answer, look);
    // No conclusion came. The first guess stands, as it did before cases were looked into.
    else if (first) await carryOut(fresh, first, look);
    else saveCase(key, { ...looked(item, Date.now()), next_at: iso(Date.now() + deps.cases!.brokenWaitMs(key, Date.now())) });
  }

  /** What a bot is asked was worded after reading many rooms, so it goes through the same judgement as an order. */
  async function cleared(item: Case, final: { answer: Verdict; guard: string }): Promise<{ answer: Verdict; guard: string }> {
    const { answer } = final;
    if (answer.verdict !== "problem" || answer.act !== "ask_bot" || !answer.message || !answer.quoted) return final;
    const all = [answer.message, answer.doneWhen].filter(Boolean).join("\n");
    const clear = deps.redact(all) !== all ? false : await deps.mayGoAhead(`봇에게 묻기: ${clip(item.signal.title, 120)}`, all).catch(() => null);
    if (clear) return final;
    if (clear === null) return { answer: { ...answer, verdict: "waiting", hours: 1 }, guard: "보낼 글의 판정이 오지 않아 잠시 뒤 다시 봄" };
    const name = deps.listBots().find((bot) => bot.id === answer.botId)?.name;
    return { answer: { ...answer, act: "decide", summary: `${clip(answer.cause || answer.summary, 140)} ${name ? `${name}에게` : "담당 봇에게"} 맡겨도 될까요?` }, guard: "대표님이 정하실 일이 섞여 있어 여쭘" };
  }

  // In "record" mode the review does not wait for any of this. It reads on the
  // side, one case after the other, and only writes down what it found.
  const toRecord: Array<{ item: Case; source: CaseSource; first: Verdict | null }> = [];
  let recording = false;

  async function recordAside(startMs: number, quiet: boolean): Promise<void> {
    if (recording || !deps.cases) return;
    recording = true;
    try {
      const others: string[] = [];
      const one = async (item: Case, source: CaseSource, first: Verdict | null) => {
        const finding = await study(item, source, first, others);
        const final = weigh(item, finding);
        noteCase(item, source, first, finding, final);
        if (final) others.push(`${item.signal.key} “${clip(item.signal.title, 60)}”: ${final.answer.verdict}. ${final.answer.summary}`);
      };
      while (toRecord.length) {
        const next = toRecord.shift()!;
        if (deps.cases.mayRead(next.source, Date.now())) await one(next.item, next.source, next.first);
      }
      if (!quiet || !deps.cases.pickDue(startMs)) return;
      for (const row of await deps.cases.pick(seenAnyway())) {
        if (!deps.cases.mayRead("board", Date.now())) break;
        const signal = pickedSignal(row);
        if (signal) await one(build({ signal, row: null }), "board", null);
      }
    } finally {
      recording = false;
    }
  }

  /** What the review reads by itself or has open already. */
  function seenAnyway(): Set<string> {
    return new Set([...collect(Date.now()).map((signal) => signal.key),
      ...(db.query("SELECT key FROM org_review_cases WHERE state IN ('problem', 'person')").all() as Array<{ key: string }>).map((row) => row.key)]);
  }

  const pickedWhy = (row: { key: string; what: string }) => new Map([[row.key, `허브봇이 열린 일 전체를 훑어보고 고른 일: ${row.what || "놔두면 늦어질 것 같음"}`]]);
  const pickedSignal = (row: { key: string; what: string }): Signal | undefined => collect(Date.now(), pickedWhy(row)).find((one) => one.key === row.key);

  /** One look. Safe to call at any time; overlapping calls return at once. */
  async function sweep(): Promise<{ checked: number }> {
    if (running || settings.tickMs <= 0) return { checked: 0 };
    const startMs = Date.now();
    checkCorrections(startMs);
    if (!deps.isReady()) return { checked: 0 };
    const briefingAt = deps.nextBriefingAt();
    const beforeBriefing = briefingAt !== null && briefingAt > startMs && briefingAt - startMs <= BRIEFING_LEAD_MS;
    if (beforeBriefing) prepareBriefing(startMs);
    if (startMs < notBefore || startMs - lastLookAt() < Math.min(settings.gapMs, BACKLOG_GAP_MS)) return { checked: 0 };
    running = true;
    try {
      const cases = deps.cases;
      const acting = cases?.mode === "act";
      const unattended = (item: { signal: Signal }) => item.signal.unattended === true || item.signal.pressing === true;
      const mayStudy = (source: CaseSource, item?: { signal: Signal }) => Boolean(cases?.mayRead(source, Date.now(), item !== undefined && unattended(item))) && Date.now() - startMs < STUDY_MS;
      // What HubBot took on it follows to the end, also when the code sees nothing wrong any more.
      const wanted = new Map<string, string>(acting && cases
        ? [...cases.openKeys(startMs)].filter(([key]) => getCase(key) !== null).map(([key, note]) => [key, `허브봇이 맡아 보고 있는 일: ${clip(note.summary, 120)}`]) : []);
      const waiting = due(collect(startMs, wanted), startMs).filter((item) => !calledBack(item, startMs));
      const followed = acting
        ? waiting.filter((item) => wanted.has(item.signal.key) && item.row !== null && item.row.state !== "fine" && item.row.state !== "fixed" && mayStudy("follow", item))
          .sort((a, b) => Number(unattended(b)) - Number(unattended(a))) : [];
      const reading = waiting.filter((item) => !followed.includes(item));
      const others: string[] = [];
      let checked = 0;
      let late = false;
      let look: Look | null = null;
      if (reading.length) {
        // What was passed over among others gets a look of its own.
        for (const key of leftOut.keys()) if (!reading.some((item) => item.signal.key === key)) leftOut.delete(key);
        const again = reading.filter((item) => leftOut.has(item.signal.key));
        const batch = (again.length ? again.slice(0, 1) : reading.slice(0, failures ? RETRY_CASES : MAX_CASES)).map(build);
        const answer = await deps.askHubBot({ ...overview(startMs, batch.map((item) => item.signal.key)), cases: batch.map((item) => item.payload) }).catch(() => null);
        look = openLook(startMs, batch.length, answer);
        checked = batch.length;
        for (const item of answer ? batch : []) {
          const verdict = answer!.cases.map((raw) => parse(item, raw)).find((parsed) => parsed !== null) ?? null;
          if (!verdict) {
            const times = (leftOut.get(item.signal.key) ?? 0) + 1;
            console.warn(`[org-review] look #${look.id}: no verdict for ${item.signal.key} (${times}), answered: ${answer!.cases.map((raw) => {
              const row = (raw ?? {}) as Record<string, unknown>;
              return `${clip(String(row.key ?? "?"), 40)}=${clip(String(row.verdict ?? "?"), 20)}`;
            }).join(", ") || "nothing"}`);
            if (times < MAX_LEFT_OUT) leftOut.set(item.signal.key, times);
            else leftOut.delete(item.signal.key);
            saveCase(item.signal.key, { ...looked(item, Date.now()), next_at: iso(times < MAX_LEFT_OUT ? Date.now() : Date.now() + 3 * HOUR_MS) });
            continue;
          }
          leftOut.delete(item.signal.key);
          const close = needsStudy(item, verdict);
          if (!acting) {
            await carryOut(item, verdict, look);
            if (close && toRecord.length < 2 * MAX_CASES && !toRecord.some((one) => one.item.signal.key === item.signal.key) && !justStudied(item.signal, Date.now())) toRecord.push({ item, source: "review", first: verdict });
            continue;
          }
          if (close && Date.now() - startMs >= STUDY_MS) {
            // No time left to read it closely. Nothing is written, so it is still due in the next look.
            late = true;
            continue;
          }
          const last = close ? justStudied(item.signal, Date.now()) : null;
          // A closer look at the very same records outweighs a new glance at them.
          if (last && last.final_verdict !== "problem") await carryOut(item, { ...verdict, verdict: "waiting", offer: null, hours: SILENT_HOURS }, look);
          else if (close && mayStudy("review", item)) await takeOn(item, "review", verdict, look, others, wanted);
          // Above the limit a problem waits to be read. The first guess alone was wrong far more often than right.
          else if (close && verdict.verdict === "problem" && !item.signal.pressing) await carryOut(item, { ...verdict, verdict: "waiting", offer: null, hours: OVER_LIMIT_HOURS }, look);
          else await carryOut(item, verdict, look);
        }
        if (!answer) {
          failures = Math.min(failures + 1, MAX_ATTEMPTS);
          notBefore = Date.now() + Math.min(settings.gapMs, BACKLOG_GAP_MS) * 2 ** (failures - 1);
          return { checked };
        }
        failures = 0;
      } else leftOut.clear();
      for (const item of followed.slice(0, MAX_FOLLOWED)) {
        if (!mayStudy("follow", item)) break;
        look ??= openLook(startMs, 1, { cases: [] });
        checked += 1;
        await takeOn(build(item), "follow", null, look, others, wanted);
      }
      const backlog = late || waiting.length > checked || leftOut.size > 0;
      // The board is read when nothing else waits, a few times a day.
      if (acting && !backlog && cases?.pickDue(startMs) && mayStudy("board")) {
        for (const row of await cases.pick(seenAnyway())) {
          if (!mayStudy("board")) break;
          const signal = pickedSignal(row);
          if (!signal) continue;
          look ??= openLook(startMs, 1, { cases: [] });
          checked += 1;
          await takeOn(build({ signal, row: getCase(row.key) }), "board", null, look, others, pickedWhy(row));
        }
      }
      if (cases?.mode === "record") void recordAside(startMs, !backlog).catch((error) => console.warn(`[org-cases] ${error instanceof Error ? error.message : String(error)}`));
      const nowMs = Date.now();
      // More to read: go on soon. Otherwise the hour is enough.
      notBefore = nowMs + (backlog || !checked ? Math.min(settings.gapMs, BACKLOG_GAP_MS) : settings.gapMs);
      if (beforeBriefing && checked) prepareBriefing(nowMs);
      return { checked };
    } finally {
      running = false;
    }
  }

  /**
   * Somebody else could not get this task moving: it is read in one of the next
   * looks, also when it was taken for settled. True only when it stands on the
   * list with that date. What a person is asked about is not taken back.
   */
  function lookSoon(taskId: number): boolean {
    return db.run(
      `UPDATE org_review_cases SET next_at = ?, state = CASE WHEN state = 'closed' THEN 'fixed' ELSE state END
        WHERE key = ? AND state IN ('fine', 'waiting', 'problem', 'fixed', 'closed')`,
      [iso(Date.now()), `task:${taskId}`],
    ).changes > 0;
  }

  /** True when this message is one of this review's questions to that bot. */
  function isQuestion(botId: string, messageId: number): boolean {
    return db.query(
      "SELECT 1 FROM messages m WHERE m.id = ?1 AND m.from_id = ?2 AND EXISTS (SELECT 1 FROM org_review_cases c, json_each(c.message_ids) q WHERE q.value = ?1) AND m.to_id = ?3",
    ).get(messageId, deps.hubBotId, botId) !== null;
  }

  /** What stands open, for HubBot's own audit and for people. */
  function report(): Record<string, unknown> {
    const nowMs = Date.now();
    const rows = db.query("SELECT * FROM org_review_cases WHERE opened_at != '' ORDER BY (state IN ('problem', 'person')) DESC, opened_at DESC LIMIT 40").all() as CaseRow[];
    const cost = db.query(
      `SELECT COUNT(*) AS looks, COALESCE(SUM(ok = 0), 0) AS failed, COALESCE(SUM(cases), 0) AS cases, COALESCE(SUM(messages), 0) AS messages,
              COALESCE(SUM(input_tokens), 0) AS input_tokens, COALESCE(SUM(output_tokens), 0) AS output_tokens
         FROM org_review_looks WHERE at >= ?`,
    ).get(iso(nowMs - DAY_MS));
    return {
      corrections: deps.corrections.since(iso(nowMs - 3 * DAY_MS)).slice(0, 20).map((row) => ({
        at: row.at, did: CORRECTION_LABEL[row.act], task_id: row.task_id, title: row.title, ...(row.act === "reassign" ? { to: deps.peerLabel(row.bot_id) } : {}),
        because: row.reason, state: row.state, outcome: row.outcome,
      })),
      last_look_at: lastLookAt() ? iso(lastLookAt()) : null,
      last_day: cost,
      ...(deps.cases && deps.cases.mode !== "off" ? { looked_into: deps.cases.report() } : {}),
      cases: rows.map((row) => ({
        key: row.key, area: AREA_LABEL[row.area], title: row.title, state: row.state, found_at: row.opened_at, fixed_at: row.fixed_at || null,
        summary: row.summary, cause: row.cause, stage: row.stage, done_when: row.done_when, tries: row.tries,
        given_to: row.bot_id ? deps.peerLabel(row.bot_id) : null, next_check_at: row.next_at || null,
      })),
    };
  }

  function start(): void {
    if (timer || settings.tickMs <= 0) return;
    timer = setInterval(() => {
      void sweep().catch((error) => console.warn(`[org-review] ${error instanceof Error ? error.message : String(error)}`));
    }, settings.tickMs);
    timer.unref?.();
  }

  function stop(): void {
    if (timer) clearInterval(timer);
    timer = null;
  }

  return { sweep, start, stop, report, isQuestion, lookSoon, collect, due };
}
