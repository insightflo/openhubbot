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
//   3. Fix. The broker checks the answer against what it offered. The one act it
//      runs by itself is a message to a bot, inside that bot's own work. What
//      only a person can decide waits for the daily briefing.
//   4. Check again. Every problem gets a time to look again. A fix is looked at
//      once more a week later, because old ways tend to come back.
//
// Limits keep it from becoming noise itself: few cases per look, few messages
// per look and per day, one open question per bot, two tries per problem, and
// no new fixes while too many are still settling.
//
// Runtime dependencies are injected, so this module never imports the broker.

import type { Database } from "bun:sqlite";
import { continuesRequest } from "./hubbot_request_thread";

export const ORG_REVIEW_MESSAGE_PREFIX = "[조직 점검]";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/** Kept small: a long read makes the LLM slow enough to time out. A backlog takes several looks. */
const MAX_CASES = 5;
/** After a look without an answer, the next one reads less. */
const RETRY_CASES = 2;
const BACKLOG_GAP_MS = 10 * MINUTE_MS;
const MAX_ATTEMPTS = 4;
const MAX_ASKS_PER_LOOK = 3;
const MAX_ASKS_PER_DAY = 12;
/** Fixes that have not settled yet. Above this, new problems wait their turn. */
const MAX_OPEN_FIXES = 6;
const MAX_TRIES = 2;
/** A case that keeps "waiting" this often needs a person to look at it. */
const MAX_WAITS = 6;
/** A bot that answered gets this long to finish its message before HubBot reads it. */
const ANSWER_SETTLE_MS = 10 * MINUTE_MS;
const REPLY_WAIT_MS = DAY_MS;
const SETTLE_CHECK_MS = 7 * DAY_MS;
const TOLD_AGAIN_MS = 3 * DAY_MS;
const BRIEFING_LEAD_MS = 45 * MINUTE_MS;
/** What waits for the briefing is read once more this long before it: overnight, much settles by itself. */
const BRIEFING_RECHECK_MS = 150 * MINUTE_MS;
/** A person reads one short briefing. The rest waits for the next one, most pressing first. */
const MAX_TOLD_PER_BRIEFING = 3;
/** Nothing new is likely while a person thinks it over, so do not pay for looks. */
const PERSON_CHECK_HOURS = 24;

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
  onChange?: boolean;
  /** An event is read once. Standing trouble is read again after this many hours. */
  again: number | "never";
  /** What the code saw, in plain words. */
  seen: string[];
  records: () => Record<string, unknown>;
};

type Case = { signal: Signal; row: CaseRow | null; payload: Record<string, unknown>; text: string };

type Verdict = {
  verdict: "fine" | "waiting" | "problem";
  hours: number | null;
  stage: string;
  cause: string;
  act: "ask_bot" | "decide" | "tell";
  botId: string;
  message: string;
  doneWhen: string;
  summary: string;
  quoted: boolean;
};

type TaskRow = {
  id: number; title: string; description: string; status: string; assignees_json: string; updates_json: string;
  room_id: string | null; created_at: string; due_at: string | null;
};
type SlotRow = { id: number; task_id: number | null; bot_id: string; title: string; scheduled_at: string; status: string; wakeup_count: number; last_wakeup_at: string | null };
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

  /** Open work that nothing carries on: no next step, past its time, or nobody there to do it. */
  function taskSignals(nowMs: number, bots: Map<string, OrgReviewBot>): Signal[] {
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
      // A slot that just came up is the wake-up's business, and held work was set aside on purpose.
      const carried = next !== undefined || series.has(task.id)
        || open.some((slot) => slot.status !== "pending" || slot.scheduled_at > iso(nowMs - DAY_MS));
      const updates = parseList(task.updates_json) as Array<{ at?: string; by?: string; kind?: string; text?: string }>;
      const lastWord = updates.filter((entry) => entry.by !== undefined && owners.includes(entry.by) && entry.at)
        .map((entry) => entry.at!).sort().at(-1) ?? task.created_at;
      const idleMs = nowMs - Date.parse(lastWord);
      const seen: string[] = [];
      let area: OrgArea = "progress";
      let rank = 5;
      if (task.due_at && task.due_at < now) {
        seen.push(`업무 기한 ${localTime(task.due_at)}이 지남`);
        rank = 1;
      }
      const late = open.find((slot) => slot.status === "pending" && slot.scheduled_at < iso(nowMs - DAY_MS)
        && (slot.last_wakeup_at ?? "") < iso(nowMs - 2 * HOUR_MS));
      if (late) {
        seen.push(`예정 시각 ${localTime(late.scheduled_at)}에서 하루 넘게 지났는데 일정이 그대로임(깨운 횟수 ${late.wakeup_count})`);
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
        rank = Math.min(rank, 2);
      }
      if (!carried && idleMs >= settings.stalledMs && !workers.some((bot) => bot.online && bot.working)) {
        seen.push(`다음 단계나 날짜가 없고 담당의 마지막 말이 ${localTime(lastWord)}임`);
      }
      if (!seen.length) continue;
      out.push({
        key: `task:${task.id}`, area, title: text(task.title, 120), rank, fingerprint: `${lastWord}|${open.length}`, again: 24, seen,
        records: () => ({
          task_id: task.id, title: text(task.title, 140), about: text(task.description, 300), status: task.status,
          owners: owners.map((id) => ({ bot_id: id, name: deps.peerLabel(id), online: bots.get(id)?.online ?? false })),
          due: task.due_at ? localTime(task.due_at) : null,
          slots: open.slice(0, 4).map((slot) => ({ at: localTime(slot.scheduled_at), title: text(slot.title, 100), status: slot.status, bot: deps.peerLabel(slot.bot_id) })),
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
      out.push({
        key: `request:${ask.id}`, area: "promise", title: text(ask.text, 100), rank: own.length ? 4 : 2, fingerprint: String(ask.id), again: "never",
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

  function collect(nowMs: number): Signal[] {
    const bots = new Map(deps.listBots().map((bot) => [bot.id, bot]));
    return [
      ...taskSignals(nowMs, bots), ...approvalSignals(nowMs), ...requestSignals(nowMs),
      ...roomSignals(nowMs, bots), ...failureSignals(nowMs), ...loadSignals(bots), ...ledgerSignals(nowMs, bots),
    ];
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
      if (!isDue(row, nowMs)) continue;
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
      seen: ["처음 보였던 신호는 지금 없음. 정말 해결됐는지 확인할 차례"],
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
    const payload = {
      key: signal.key, area: AREA_LABEL[signal.area], title: signal.title, seen: signal.seen, ...signal.records(),
      ...(before ? { before } : {}),
    };
    return { signal, row, payload, text: JSON.stringify(payload) };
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
        .map((bot) => ({ bot_id: bot.id, name: bot.name, does: text(bot.does, 90), open_tasks: load.get(bot.id) ?? 0 })),
      // One matter often shows in several places. It is raised once.
      already_raised: (db.query("SELECT * FROM org_review_cases WHERE state IN ('problem', 'person') ORDER BY opened_at DESC LIMIT 20").all() as CaseRow[])
        .filter((row) => !reading.includes(row.key)).map((row) => ({ key: row.key, title: clip(row.title, 80), summary: clip(row.summary, 140) })),
    };
  }

  // -- Answers -------------------------------------------------------------

  function parse(item: Case, raw: unknown): Verdict | null {
    if (!raw || typeof raw !== "object") return null;
    const row = raw as Record<string, unknown>;
    if (row.key !== item.signal.key) return null;
    const { verdict, act } = row;
    if (verdict !== "fine" && verdict !== "waiting" && verdict !== "problem") return null;
    const line = (value: unknown, max: number) => text(typeof value === "string" ? value : "", max);
    const quote = typeof row.quote === "string" ? row.quote.replace(/\s+/g, " ").trim() : "";
    return {
      verdict,
      hours: typeof row.check_after_hours === "number" && Number.isFinite(row.check_after_hours) ? row.check_after_hours : null,
      stage: line(row.stage, 40), cause: line(row.cause, 240),
      act: act === "ask_bot" || act === "tell" ? act : "decide",
      botId: typeof row.bot_id === "string" ? row.bot_id.trim() : "",
      message: line(row.message, 600), doneWhen: line(row.done_when, 160), summary: line(row.summary, 200),
      // The payload is JSON, so compare with its own escapes undone by a round trip.
      quoted: quote.length >= 4 && item.text.includes(JSON.stringify(quote).slice(1, -1)),
    };
  }

  function hoursFrom(nowMs: number, hours: number | null, fallback: number): string {
    return iso(nowMs + Math.min(168, Math.max(1, hours ?? fallback)) * HOUR_MS);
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
    // Without a daily briefing there is nothing to wait for.
    if (deps.nextBriefingAt() === null) queuePending(nowMs, Number.MAX_SAFE_INTEGER);
  }

  /** Chooses what the coming briefing says: decisions first, promises and work before old records. */
  function queuePending(nowMs: number, max: number): void {
    const already = Number((db.query("SELECT COUNT(*) AS n FROM org_review_cases WHERE told_at > ?").get(iso(nowMs - DAY_MS / 2)) as { n: number }).n);
    const rows = db.query(
      `SELECT * FROM org_review_cases WHERE pending != '' AND state = 'person'
        ORDER BY decision DESC, CASE area WHEN 'promise' THEN 0 WHEN 'owner' THEN 1 WHEN 'progress' THEN 1 WHEN 'failure' THEN 2 ELSE 3 END, opened_at LIMIT ?`,
    ).all(Math.max(0, max - already)) as CaseRow[];
    for (const row of rows) {
      deps.queueBriefing({
        key: `case:${row.key}`, decision: row.decision === 1, botId: row.bot_id || null,
        title: `${row.decision === 1 ? "결정 필요" : "살펴볼 일"}: ${clip(row.title, 100)}`, summary: row.pending,
      });
      saveCase(row.key, { ...row, pending: "", told_at: iso(nowMs) });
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
        saveCase(signal.key, { ...looked, state, waits, pending: "", next_at: hoursFrom(nowMs, answer.hours, 12) });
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
      tell(item, answer, found, nowMs, answer.act === "decide" || slips > 1, slipped ? "고쳤던 일이 다시 나타났습니다." : "");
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
        if (!row.incident) deps.setIncident(incident, `${tries}번 말을 걸었지만 답이 없습니다: ${clip(signal.title, 80)}`, true);
        saveCase(signal.key, { ...found, state: "problem", incident, next_at: hoursFrom(nowMs, null, 12) });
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
      "(이미 맡았거나 승인된 범위 안에서만 진행해 주세요. 돈, 삭제, 외부 발송·발행, 배포, 비밀값이 필요하면 하지 말고 무엇이 필요한지 알려 주세요. 이 메시지에 답글로, 한 일과 다음 단계·날짜를 짧게 적어 주세요.)",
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

  /** One line on how the organization stands. Quiet when nothing is open and nothing happened. */
  function queueHealth(nowMs: number): void {
    const since = iso(nowMs - DAY_MS);
    const rows = db.query("SELECT * FROM org_review_cases WHERE opened_at != ''").all() as CaseRow[];
    const open = rows.filter((row) => row.state === "problem" || row.state === "person");
    const found = rows.filter((row) => row.opened_at >= since).length;
    const fixed = rows.filter((row) => row.fixed_at >= since).length;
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

  /** One look. Safe to call at any time; overlapping calls return at once. */
  async function sweep(): Promise<{ checked: number }> {
    if (running || settings.tickMs <= 0 || !deps.isReady()) return { checked: 0 };
    const startMs = Date.now();
    const briefingAt = deps.nextBriefingAt();
    const beforeBriefing = briefingAt !== null && briefingAt > startMs && briefingAt - startMs <= BRIEFING_LEAD_MS;
    if (beforeBriefing) prepareBriefing(startMs);
    if (startMs < notBefore || startMs - lastLookAt() < Math.min(settings.gapMs, BACKLOG_GAP_MS)) return { checked: 0 };
    running = true;
    try {
      const waiting = due(collect(startMs), startMs);
      if (!waiting.length) {
        notBefore = startMs + Math.min(settings.gapMs, BACKLOG_GAP_MS);
        return { checked: 0 };
      }
      const cases = waiting.slice(0, failures ? RETRY_CASES : MAX_CASES).map(build);
      const answer = await deps.askHubBot({ ...overview(startMs, cases.map((item) => item.signal.key)), cases: cases.map((item) => item.payload) }).catch(() => null);
      const nowMs = Date.now();
      // Written before anything goes out, and counted with each message: a restart must not lift the limits.
      const lookId = Number(db.run(
        "INSERT INTO org_review_looks (at, ok, cases, problems, messages, input_tokens, output_tokens, duration_ms) VALUES (?, ?, ?, 0, 0, ?, ?, ?)",
        [iso(nowMs), answer ? 1 : 0, cases.length, answer?.inputTokens ?? null, answer?.outputTokens ?? null, nowMs - startMs],
      ).lastInsertRowid);
      let sent = 0;
      for (const item of answer ? cases : []) {
        const verdict = answer!.cases.map((raw) => parse(item, raw)).find((parsed) => parsed !== null) ?? null;
        if (!verdict) {
          // Left out of the answer. Read it again later, not at once.
          saveCase(item.signal.key, {
            state: "waiting", ...(item.row ?? {}), area: item.signal.area, title: item.signal.title, fingerprint: item.signal.fingerprint,
            looked_at: iso(nowMs), next_at: iso(nowMs + 3 * HOUR_MS),
          });
          continue;
        }
        const went = apply(item, verdict, nowMs, sent);
        if (went) sent += 1;
        db.run("UPDATE org_review_looks SET problems = problems + ?, messages = messages + ? WHERE id = ?", [verdict.verdict === "problem" ? 1 : 0, went ? 1 : 0, lookId]);
      }
      if (!answer) {
        failures = Math.min(failures + 1, MAX_ATTEMPTS);
        notBefore = nowMs + Math.min(settings.gapMs, BACKLOG_GAP_MS) * 2 ** (failures - 1);
        return { checked: cases.length };
      }
      failures = 0;
      // More to read: go on soon. Otherwise the hour is enough.
      notBefore = nowMs + (waiting.length > cases.length ? Math.min(settings.gapMs, BACKLOG_GAP_MS) : settings.gapMs);
      if (beforeBriefing) prepareBriefing(nowMs);
      return { checked: cases.length };
    } finally {
      running = false;
    }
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
      last_look_at: lastLookAt() ? iso(lastLookAt()) : null,
      last_day: cost,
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

  return { sweep, start, stop, report, isQuestion, collect, due };
}
