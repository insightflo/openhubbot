// Decisions that wait for a person.
//
// A bot can mark a record "a person has to decide", the organization review can
// end on a question, a deadline can need a yes. Each of these had a way of its own
// to the person, and each could end in silence: a mark that never became a
// question, a question that lost its turn, one that was shown once and forgotten.
// Here every one of them is a row that stays open until it has an answer or an end.
//
//   1. Collect. Plain code finds the marks and takes questions from other modules.
//   2. Read. HubBot (Rust `/internal/person-questions`, no tools) turns one mark
//      into clear questions, or says that it was settled already, that the bots
//      can settle it themselves, or that the same question is open.
//   3. Ask. The daily briefing carries a few, by turn: what runs out first, then
//      what was never shown, then what is due again. With the first showing a card
//      is laid down without a sound, so that one press answers it.
//   4. Remind. Without an answer it comes back, sooner near a deadline. Only one
//      that runs out before the next briefing rings by itself.
//      One that was asked often is not asked again and again: it is named in one
//      line now and then, and its card stays.
//   5. Close. An answer, a settled record or a passed deadline ends it everywhere.
//      One that ends without an answer is told once, and so is the waiting bot.
//
// The model only words and sorts. What it may change is decided here: "settled"
// needs a person's own words from after the question arose, a deadline needs its
// date in the text.
// Runtime dependencies are injected, so this module never imports the broker.
//
// Licensed under AGPL-3.0 (see LICENSE).

import type { Database } from "bun:sqlite";
import { BRIEFING_QUESTION_PRIORITY, BRIEFING_QUESTION_TTL_MS } from "./hubbot_briefing";

export const PERSON_QUESTION_KEY = "person-question:";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/** A person reads one short briefing. What runs out before the next one comes on top of these. */
const MAX_PER_BRIEFING = 5;
/** Days until a question without a near deadline comes back, by how often it was shown. */
const AGAIN_DAYS = [2, 4, 7];
/** Shown this often without an answer and without a deadline, it is only named now and then. */
const MAX_SHOWN = 4;
const PARKED_DAYS = 14;
/** Titles in one line of the briefing. */
const MAX_NAMED = 4;
const DAYS_BEFORE_DUE = [3, 1];
/** Shown a moment ago is not worth showing again. */
const REST_MS = 12 * HOUR_MS;
const RING_FROM_HOUR = 7;
const RING_UNTIL_HOUR = 23;
const MAX_RINGS_PER_DAY = 3;
/** A briefing takes a while to write, and may need another try. */
const BRIEFING_WRITE_MS = 45 * MINUTE_MS;
/** The last hours before it runs out. */
const LAST_HOURS_MS = 4 * HOUR_MS;
/** What is about to be shown is read once more, but not twice in this time. */
const FRESH_MS = 3 * HOUR_MS;
/** However much the person writes, one question is read this often at most. */
const AGAIN_GAP_MS = 30 * MINUTE_MS;
const CARD_WAIT_MS = DAY_MS;
const RETRY_BASE_MS = 5 * MINUTE_MS;
const RETRY_MAX_MS = 60 * MINUTE_MS;
/** After this many looks without an answer it is asked in the record's own words. */
const MAX_ATTEMPTS = 4;
const MAX_LOOKS_PER_DAY = 80;
/** On top of them, only for what is about to be shown: did the person answer it meanwhile? */
const MAX_SHOWING_LOOKS = 20;
/** This many failures in a row are the model's, not the records': every look rests for a while. */
const FAILURES_TO_REST = 3;
/** Asked in the raiser's own words so far. It is tried again this much later, with this share of the looks. */
const UNREAD_AGAIN_MS = HOUR_MS;
const MAX_LOOKS_WITH_UNREAD = 40;
/** Looks because the person wrote something, a share of the ones above. */
const MAX_SAID_LOOKS_PER_DAY = 30;
const SAID_LOOK = "said:";
const MAX_ITEMS = 5;
const LOOKBACK_MS = 30 * DAY_MS;
/** Words in HubBot's room this soon after a question was shown are likely about it. */
const REPLY_MS = 2 * HOUR_MS;
/** HubBot clips a briefing item here (Rust `format_pending_briefing_items_block`). */
const SUMMARY_MAX = 240;
const HORIZON_MS = 366 * DAY_MS;
/** Rows that ended are kept for a while, to say what became of a question. */
const KEEP_MS = 90 * DAY_MS;

/** `queue`: another module put it into the briefing queue. `task`: a finished task waits for its confirmation. */
export type QuestionSource = "ledger" | "queue" | "schedule" | "task" | "approval" | "module";
type State = "new" | "open" | "answered" | "settled" | "expired";

export interface PersonQuestionRow {
  id: number;
  hub_id: string;
  key: string;
  source: QuestionSource;
  bot_id: string;
  task_id: number | null;
  state: State;
  title: string;
  question: string;
  situation: string;
  /** The raiser's own words, to see when they change. */
  raised: string;
  options_json: string;
  recommend: string;
  reason: string;
  due_at: string;
  /** 1: bots could settle it, so it takes the last turn. */
  minor: number;
  /** 0: answered elsewhere (a task's own button), so no card is laid down. */
  card: number;
  approval_id: number | null;
  /** 1: the card was laid down here, not by a bot. */
  own_card: number;
  shown_count: number;
  last_shown_at: string;
  shown_message_id: number | null;
  rang_at: string;
  next_at: string;
  /** After a look without an answer: not read before this time. */
  retry_at: string;
  read_at: string;
  /** Looks without an answer. `MAX_ATTEMPTS` on an open one: it stands in the raiser's own words. */
  attempts: number;
  outcome: string;
  /** When the question arose. */
  created_at: string;
  closed_at: string;
  /** The question that speaks for this one too. It ended here and hears that one's outcome. */
  follows: number | null;
  /** 1 once the person heard that it ended without an answer. */
  told: number;
  /** Exact originating room/message anchor when known (additive, never guessed). */
  source_room_id?: string;
  source_message_id?: number | null;
}

export interface RaiseInput {
  key: string;
  source: QuestionSource;
  botId: string | null;
  taskId?: number | null;
  title: string;
  /** What is known, in the raiser's words. */
  summary: string;
  dueAt?: string | null;
  /** When the question arose, if that was earlier. Only words from after it can settle it. */
  askedAt?: string | null;
  /** A question that is complete as it stands. Without it HubBot words the question. */
  ready?: { question: string; options?: string[]; recommend?: string; reason?: string };
  card?: boolean;
  approvalId?: number | null;
  sourceRoomId?: string | null;
  sourceMessageId?: number | null;
}

export interface PersonQuestionDeps {
  db: Database;
  hubId: string;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** Returns the raw `items` array, or null when no answer came. */
  read: (look: Record<string, unknown>) => Promise<unknown[] | null>;
  peerLabel: (id: string) => string;
  isBot: (id: string) => boolean;
  humanIds: () => string[];
  timeZone: () => string;
  toUtc: (localDate: string, timeOfDay: string, timeZone: string) => string | null;
  redact: (text: string) => string;
  /** Lays a card down without a message or a sound. Null when it could not. */
  openCard: (card: { botId: string; taskId: number | null; title: string; summary: string; options: string[] }) => number | null;
  cancelCard: (approvalId: number, reason: string) => void;
  /** Takes the mark off a ledger row. `next` replaces its next step. */
  clearMark: (ledgerId: number, next?: string) => void;
  tellBot: (botId: string, text: string) => void;
  /** True when HubBot may let the bots settle this by themselves. Null when nobody could say. */
  mayLeaveToBots: (what: string, text: string) => Promise<boolean | null>;
  /** Posts one question at once, with a sound. Returns the message id. */
  ring: (text: string) => number | null;
  queueBriefing: (item: { key: string; botId: string | null; title: string; summary: string; expiresAt: number }) => void;
  dropBriefing: (key: string) => void;
  /** The next daily briefing, or null when there is none. */
  nextBriefingAt: () => number | null;
  /** The room where the briefing lands. */
  homeRoomId: string;
  settings: { tickMs: number; settleMs: number; ring: boolean };
}

type LedgerRow = { id: number; bot_id: string; topic_key: string; topic: string; status: string; summary: string; next_action: string; task_id: number | null; created_at: string; updated_at: string };
type ApprovalRow = { id: number; requester_id: string; title: string; summary: string; status: string; selected_option: string | null; decision_note: string | null; created_at: string; decided_at: string | null; replaced_by?: number | null; source_room_id?: string | null; source_message_id?: number | null };
type QueueRow = { id: number; bot_id: string | null; source_room_id: string | null; title: string; summary: string; dedup_key: string; created_at: number; expires_at: number | null };
type Message = { id: number; text: string; sent_at: string; room_id: string | null; reply_to_id: number | null };
/** `by`: the bot that asked, on an approval. `quoted`: a message that quotes the question itself. */
type Source = { ref: string; text: string; by?: string; quoted?: boolean };

type Item = {
  verdict: "ask" | "settled" | "internal" | "same";
  ref: string;
  quote: string;
  same: { question?: number; card?: number };
  title: string;
  question: string;
  situation: string;
  options: string[];
  recommend: string;
  reason: string;
  due: string;
};

const OPEN = "state IN ('new', 'open')";
/** `schedule_followups` books these slots, a week before the date. */
const ASK_SLOT_PREFIX = "대표님께 여쭙기:";
const ASK_AHEAD_MS = 7 * DAY_MS;

/** Words that stand in any question or answer and so tie none to another, with their endings. */
const GENERIC = /^(?:확인|승인|거절|수정|결정|여부|요청|일정|완료|대기|진행|업무|필요|관련|대표|허브봇|질문|답변|선택|추천|보류|처리|검토|내용|오늘|내일|그건|이건|저건|그거|이거|그대로|좋아|해줘|할게|하자|네네|알겠|감사|부탁)\p{L}{0,4}$|^(?:the|and|for|yes|no|ok|okay|to|of|is|it|this|that|please|approved?|confirm(?:ed)?|reject(?:ed)?|decision|decide|done|task|request|pending)$/u;

const iso = (ms: number): string => new Date(ms).toISOString();
const flat = (text: string): string => text.replace(/\s+/g, " ").trim();
const clip = (text: string, max: number): string => {
  const line = flat(text);
  return line.length <= max ? line : `${line.slice(0, max - 1)}…`;
};
const marks = (values: readonly unknown[]): string => values.map(() => "?").join(", ");

/** The question as the person reads it. One that nobody put into words yet speaks in the raiser's. */
function wording(row: PersonQuestionRow, due: string, max: number, note = ""): string {
  const rest = [row.recommend ? `추천: ${row.recommend}.` : "", due ? `기한: ${due}.` : "", note].filter(Boolean).join(" ");
  const reason = row.recommend && row.reason ? `추천: ${row.recommend} (${row.reason}).` : "";
  const full = [row.question || row.situation, reason || (row.recommend ? `추천: ${row.recommend}.` : ""), due ? `기한: ${due}.` : "", note].filter(Boolean).join(" ");
  return full.length <= max ? full : `${clip(row.question || row.situation, max - rest.length - 1)} ${rest}`.trim();
}

export function ensurePersonQuestionSchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS person_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hub_id TEXT NOT NULL DEFAULT 'default',
    key TEXT NOT NULL,
    source TEXT NOT NULL,
    bot_id TEXT NOT NULL DEFAULT '',
    task_id INTEGER,
    state TEXT NOT NULL DEFAULT 'new',
    title TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL DEFAULT '',
    situation TEXT NOT NULL DEFAULT '',
    raised TEXT NOT NULL DEFAULT '',
    options_json TEXT NOT NULL DEFAULT '[]',
    recommend TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    due_at TEXT NOT NULL DEFAULT '',
    minor INTEGER NOT NULL DEFAULT 0,
    card INTEGER NOT NULL DEFAULT 1,
    approval_id INTEGER,
    own_card INTEGER NOT NULL DEFAULT 0,
    shown_count INTEGER NOT NULL DEFAULT 0,
    last_shown_at TEXT NOT NULL DEFAULT '',
    shown_message_id INTEGER,
    rang_at TEXT NOT NULL DEFAULT '',
    next_at TEXT NOT NULL DEFAULT '',
    retry_at TEXT NOT NULL DEFAULT '',
    read_at TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT '',
    follows INTEGER,
    told INTEGER NOT NULL DEFAULT 0,
    source_room_id TEXT NOT NULL DEFAULT '',
    source_message_id INTEGER
  )`);
  const existingCols = new Set(
    (db.query("PRAGMA table_info(person_questions)").all() as Array<{ name: string }>).map((c) => c.name),
  );
  if (!existingCols.has("source_room_id")) {
    db.run("ALTER TABLE person_questions ADD COLUMN source_room_id TEXT NOT NULL DEFAULT ''");
  }
  if (!existingCols.has("source_message_id")) {
    db.run("ALTER TABLE person_questions ADD COLUMN source_message_id INTEGER");
  }
  db.run("CREATE INDEX IF NOT EXISTS idx_person_questions_state ON person_questions(hub_id, state, key)");
  // One record can hold several decisions, and it changes: what was read is remembered by its text.
  db.run(`CREATE TABLE IF NOT EXISTS person_question_marks (
    hub_id TEXT NOT NULL DEFAULT 'default',
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL DEFAULT '',
    ledger_id INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (hub_id, key)
  )`);
  db.run(`CREATE TABLE IF NOT EXISTS person_question_looks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hub_id TEXT NOT NULL DEFAULT 'default', at TEXT NOT NULL, key TEXT NOT NULL, ok INTEGER NOT NULL
  )`);
  db.run("CREATE INDEX IF NOT EXISTS idx_person_question_looks_at ON person_question_looks(hub_id, at)");
}

export function createPersonQuestions(deps: PersonQuestionDeps) {
  const { db, hubId, settings } = deps;
  const on = settings.tickMs > 0;
  let running = false;
  let timer: ReturnType<typeof setInterval> | null = null;

  // -- Rows ----------------------------------------------------------------

  const get = (id: number): PersonQuestionRow | null =>
    db.query("SELECT * FROM person_questions WHERE hub_id = ? AND id = ?").get(hubId, id) as PersonQuestionRow | null;
  const openRows = (where = "", ...params: Array<string | number>): PersonQuestionRow[] =>
    db.query(`SELECT * FROM person_questions WHERE hub_id = ? AND ${OPEN} ${where} ORDER BY id`).all(hubId, ...params) as PersonQuestionRow[];
  /** A record's own questions: `key` for the first one, `key` and a number on the next line for the others. */
  const openOf = (key: string): PersonQuestionRow[] =>
    openRows("AND (key = ? OR substr(key, 1, ?) = ?)", key, key.length + 1, `${key}\n`);

  function save(id: number, patch: Partial<PersonQuestionRow>): void {
    const entries = Object.entries(patch);
    if (!entries.length) return;
    db.run(`UPDATE person_questions SET ${entries.map(([name]) => `${name} = ?`).join(", ")} WHERE hub_id = ? AND id = ?`,
      [...entries.map(([, value]) => value as string | number | null), hubId, id]);
  }

  function insert(input: Partial<PersonQuestionRow> & Pick<PersonQuestionRow, "key" | "source">, nowMs: number): number {
    const row = { hub_id: hubId, created_at: iso(nowMs), ...input };
    const names = Object.keys(row);
    return Number(db.run(`INSERT INTO person_questions (${names.join(", ")}) VALUES (${marks(names)})`,
      Object.values(row) as Array<string | number | null>).lastInsertRowid);
  }

  const localDay = (ms: number): string => local(ms).slice(0, 10);
  function local(ms: number): string {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: deps.timeZone(), year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(ms));
    const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
    return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
  }
  /** "1월 4일 10:00", and only the day when it runs to the end of it. */
  function dueLabel(row: PersonQuestionRow): string {
    if (!row.due_at) return "";
    const at = local(Date.parse(row.due_at));
    const day = `${Number(at.slice(5, 7))}월 ${Number(at.slice(8, 10))}일`;
    return at.endsWith("23:59") ? day : `${day} ${at.slice(11)}`;
  }

  // -- Closing -------------------------------------------------------------

  /** Ends a question. Everything that still shows it goes with it, and so does its record's mark. */
  function close(row: PersonQuestionRow, state: Exclude<State, "new" | "open">, outcome: string, nowMs: number, next = ""): void {
    db.transaction(() => {
      save(row.id, { state, outcome: clip(outcome, 300), closed_at: iso(nowMs), told: state === "expired" ? 0 : 1 });
      deps.dropBriefing(`${PERSON_QUESTION_KEY}${row.id}`);
      // A bot's own card is its own to take back.
      if (row.approval_id !== null && row.own_card === 1 && state !== "answered") deps.cancelCard(row.approval_id, clip(outcome, 200));
      if (next) finishRecord(row, next);
    })();
    tellFollowers(row, state, outcome, next);
  }

  /** Others asked the same: their marks end with it, and their bots hear what came of it. */
  function tellFollowers(row: PersonQuestionRow, state: State, outcome: string, next: string): void {
    const waiting = db.query("SELECT * FROM person_questions WHERE hub_id = ? AND follows = ?").all(hubId, row.id) as PersonQuestionRow[];
    for (const other of waiting) {
      save(other.id, { follows: null });
      if (other.source === "ledger") {
        const mark = db.query("SELECT ledger_id FROM person_question_marks WHERE hub_id = ? AND key = ?").get(hubId, recordKey(other)) as { ledger_id: number | null } | null;
        // Its bot took the mark off meanwhile.
        if (!mark?.ledger_id || !markedRow(mark.ledger_id)) continue;
        finishRecord(other, next || outcome);
      }
      if (other.bot_id === row.bot_id || !deps.isBot(other.bot_id)) continue;
      deps.tellBot(other.bot_id, state === "answered" || state === "settled"
        ? `[결정 전달] "${other.title || row.title}"은 다른 봇이 여쭌 "${row.title}"과 같은 질문이라 한 번만 여쭸고, 이렇게 끝났습니다: ${clip(outcome, 200)}\n이 결과가 답이 되는지 확인하고 이어 가 주세요. 같은 일을 두 번 하지 말고, 돈, 삭제, 외부 발송·발행, 배포가 필요하면 승인 요청을 따로 올려 주세요.`
        : `[허브봇] 대표님께 여쭙던 "${other.title || row.title}"을 닫았습니다. ${clip(outcome, 200)}. 승인된 것이 아니니 진행하지 말고, 아직 필요한 일이면 새 기한과 함께 원장에 다시 적어 주세요.`);
    }
  }

  /** The record behind a question that ended, once none of its questions is open any more. */
  function finishRecord(row: PersonQuestionRow, next: string): boolean {
    if (row.source !== "ledger") return false;
    const key = recordKey(row);
    if (openOf(key).length) return false;
    const mark = db.query("SELECT ledger_id, fingerprint FROM person_question_marks WHERE hub_id = ? AND key = ?").get(hubId, key) as { ledger_id: number | null; fingerprint: string } | null;
    const ledger = mark?.ledger_id ? markedRow(mark.ledger_id) : null;
    // The bot wrote something new under the mark: that is read first, not wiped.
    if (!ledger || fingerprint(ledger) !== mark!.fingerprint) return false;
    deps.clearMark(ledger.id, clip(next, 240));
    return true;
  }

  const recordKey = (row: PersonQuestionRow): string => row.key.split("\n")[0]!;
  const markedRow = (id: number): LedgerRow | null =>
    db.query("SELECT * FROM shared_states WHERE id = ? AND superseded_by IS NULL AND needs_ceo_decision = 1").get(id) as LedgerRow | null;

  // -- Collecting ----------------------------------------------------------

  /** Takes a question in. The same key updates the open one, so asking again never doubles it. */
  function raise(input: RaiseInput, nowMs = Date.now()): number | null {
    if (!on) return null;
    const title = deps.redact(clip(input.title, 120));
    const situation = deps.redact(clip(input.summary, 600));
    const known = openOf(input.key)[0];
    if (known && !input.ready) {
      // New facts are read once more. The question keeps the words that the person may have seen.
      if (known.raised !== situation) save(known.id, { raised: situation, ...(known.state === "new" ? { situation } : { read_at: "" }) });
      if (input.dueAt && input.dueAt !== known.due_at) save(known.id, { due_at: input.dueAt });
      if (input.sourceRoomId && !known.source_room_id) save(known.id, { source_room_id: input.sourceRoomId });
      if (input.sourceMessageId && !known.source_message_id) save(known.id, { source_message_id: input.sourceMessageId });
      return known.id;
    }
    const facts: Partial<PersonQuestionRow> = {
      bot_id: input.botId ?? "", task_id: input.taskId ?? null, title, situation, raised: situation, card: input.card === false ? 0 : 1,
      ...(input.dueAt ? { due_at: input.dueAt } : {}),
      ...(input.approvalId ? { approval_id: input.approvalId } : {}),
      ...(input.sourceRoomId ? { source_room_id: input.sourceRoomId } : {}),
      ...(input.sourceMessageId ? { source_message_id: input.sourceMessageId } : {}),
      ...(input.ready ? {
        state: "open" as const, question: deps.redact(clip(input.ready.question, 300)),
        options_json: JSON.stringify((input.ready.options ?? []).map((option) => deps.redact(clip(option, 60))).slice(0, 4)),
        recommend: deps.redact(clip(input.ready.recommend ?? "", 60)), reason: deps.redact(clip(input.ready.reason ?? "", 160)), read_at: iso(nowMs),
      } : {}),
    };
    if (known) {
      save(known.id, facts);
      return known.id;
    }
    return insert({ key: input.key, source: input.source, ...facts, ...(input.askedAt ? { created_at: input.askedAt } : {}) }, nowMs);
  }

  /** The raiser saw that it is over. */
  function settle(key: string, outcome: string, nowMs = Date.now()): void {
    if (!on) return;
    for (const row of openOf(key)) close(row, "settled", outcome, nowMs);
  }

  const ledgerKey = (row: Pick<LedgerRow, "bot_id" | "topic_key">): string => `ledger:${row.bot_id}:${row.topic_key}`;
  const fingerprint = (row: LedgerRow): string => Bun.hash([row.topic, row.status, row.summary, row.next_action].join("\n")).toString(36);
  const isOver = (status: string): boolean => status === "done" || status === "dropped";

  const markedLedger = (): LedgerRow[] => db.query(
    "SELECT * FROM shared_states WHERE needs_ceo_decision = 1 AND superseded_by IS NULL AND poison_flagged = 0 ORDER BY id",
  ).all() as LedgerRow[];

  function collect(nowMs: number): void {
    collectLedger(nowMs);
    collectQueue(nowMs);
    collectCards(nowMs);
    collectSlots(nowMs);
    for (const row of openRows("AND task_id IS NOT NULL AND source IN ('task', 'queue')")) {
      const task = db.query("SELECT status, status_changed_at FROM tasks WHERE id = ?").get(row.task_id) as { status: string; status_changed_at: string | null } | null;
      // Some questions are about a finished task, so only one that ended since then settles anything.
      const over = row.source === "task" ? task?.status !== "review" : task?.status === "done" && (task.status_changed_at ?? "") > row.created_at;
      if (!task || over) close(row, "settled", "업무에서 정리됨", nowMs);
    }
  }

  function collectLedger(nowMs: number): void {
    // The work ended and the mark stayed behind.
    for (const row of markedLedger()) if (isOver(row.status)) deps.clearMark(row.id);
    for (const row of openRows("AND source = 'ledger'")) {
      const mark = db.query("SELECT ledger_id FROM person_question_marks WHERE hub_id = ? AND key = ?").get(hubId, recordKey(row)) as { ledger_id: number | null } | null;
      const seen = mark?.ledger_id ? db.query("SELECT * FROM shared_states WHERE id = ?").get(mark.ledger_id) as (LedgerRow & { needs_ceo_decision: number; superseded_by: number | null }) | null : null;
      const latest = db.query("SELECT status FROM shared_states WHERE bot_id = ? AND topic_key = ? AND superseded_by IS NULL ORDER BY id DESC LIMIT 1")
        .get(seen?.bot_id ?? "", seen?.topic_key ?? "") as { status: string } | null;
      // Somebody took the mark off, or the work ended. A bot that only wrote its next
      // report and left the mark out has not answered the question: that one stays.
      if (!seen || (seen.superseded_by === null && seen.needs_ceo_decision === 0) || (latest && isOver(latest.status))) close(row, "settled", "기록에서 정리됨", nowMs);
    }
  }

  /**
   * Questions that wait in the briefing queue. There one is shown once and gone, or
   * runs out unseen, so it is looked after here instead.
   */
  function collectQueue(nowMs: number): void {
    const rows = db.query(
      `SELECT * FROM hubbot_briefing_items WHERE hub_id = ? AND processed_at IS NULL AND priority >= ? AND substr(dedup_key, 1, ?) != ? ORDER BY id`,
    ).all(hubId, BRIEFING_QUESTION_PRIORITY, PERSON_QUESTION_KEY.length, PERSON_QUESTION_KEY) as QueueRow[];
    for (const row of rows) {
      const taskId = Number(/^task:(\d+)$/.exec(row.source_room_id ?? "")?.[1] ?? 0) || null;
      const isReview = row.dedup_key.startsWith("task-review:");
      // The usual time in the queue says nothing about the matter. A date does, and only
      // the ones from `schedule_followups` stay in the queue two days past it.
      const dated = row.expires_at !== null && row.expires_at !== row.created_at + BRIEFING_QUESTION_TTL_MS;
      const extra = row.dedup_key.startsWith("schedule-followup:") ? 2 * DAY_MS : 0;
      db.transaction(() => {
        raise({
          key: `queue:${row.dedup_key}`, source: isReview ? "task" : "queue", botId: row.bot_id, taskId, title: row.title, summary: row.summary,
          askedAt: iso(row.created_at), dueAt: dated ? iso(row.expires_at! - extra) : null,
          ...(row.source_room_id ? { sourceRoomId: row.source_room_id } : {}),
          // Its answer is the button on the task.
          ...(isReview ? { card: false, ready: { question: `${row.title}. ${row.summary}` } } : {}),
        }, nowMs);
        deps.dropBriefing(row.dedup_key);
      })();
    }
  }

  const cardOf = (id: number): ApprovalRow | null => db.query("SELECT * FROM human_approvals WHERE id = ?").get(id) as ApprovalRow | null;

  /** Answers given on a card, and bots' own cards that nobody answered for a day. */
  function collectCards(nowMs: number): void {
    for (const row of openRows("AND approval_id IS NOT NULL")) {
      const card = cardOf(row.approval_id!);
      if (!card || card.status === "pending") continue;
      if (card.replaced_by) {
        // The same request came up again, and the newer card took over.
        save(row.id, { approval_id: card.replaced_by, own_card: 0 });
        continue;
      }
      if (card.status === "cancelled") {
        close(row, "settled", "카드가 취소됨", nowMs, "대표님께 여쭙던 카드가 취소됨");
        continue;
      }
      const answer = answerOf(card);
      close(row, "answered", answer, nowMs, `대표님 결정(${localDay(Date.parse(card.decided_at ?? iso(nowMs))).slice(5)}): ${row.title} → ${answer}`);
    }
    const waiting = db.query(
      `SELECT * FROM human_approvals a WHERE a.status = 'pending' AND a.created_at < ? AND a.vault_lease_meta_json IS NULL
          AND NOT EXISTS (SELECT 1 FROM person_questions q WHERE q.hub_id = ? AND q.approval_id = a.id AND q.${OPEN})`,
    ).all(iso(nowMs - CARD_WAIT_MS), hubId) as ApprovalRow[];
    for (const card of waiting) raise(ofCard(card), nowMs);
  }

  const ofCard = (card: ApprovalRow): RaiseInput => ({
    key: `approval:${card.id}`, source: "approval", botId: card.requester_id, title: card.title, summary: card.summary, approvalId: card.id, askedAt: card.created_at,
    ...(card.source_room_id ? { sourceRoomId: card.source_room_id } : {}),
    ...(card.source_message_id ? { sourceMessageId: card.source_message_id } : {}),
    ready: { question: clip(card.summary, 200) || card.title },
  });

  const answerOf = (card: ApprovalRow): string => {
    const word = card.status === "approved" ? "승인" : card.status === "rejected" ? "거절" : "수정 지시";
    const said = [card.selected_option, card.decision_note].map((part) => flat(part ?? "")).filter(Boolean).join(", ");
    return deps.redact(clip(said ? `${word}, ${said}` : word, 200));
  };

  /** A slot that only wakes a bot to ask the person. Whether the bot does or not, the question itself is here. */
  function collectSlots(nowMs: number): void {
    const until = Math.max(nowMs, deps.nextBriefingAt() ?? nowMs) + HOUR_MS;
    const slots = db.query(
      `SELECT id, bot_id, task_id, title, why, details, scheduled_at, created_at FROM bot_schedules
        WHERE status != 'done' AND source = 'report_followup' AND substr(title, 1, ?) = ? AND scheduled_at <= ? AND scheduled_at > ?`,
    ).all(ASK_SLOT_PREFIX.length, ASK_SLOT_PREFIX, iso(until), iso(nowMs - ASK_AHEAD_MS)) as Array<{ id: number; bot_id: string; task_id: number | null; title: string; why: string; details: string; scheduled_at: string; created_at: string }>;
    for (const slot of slots) {
      const key = `slot:${slot.id}`;
      if (db.query("SELECT 1 FROM person_questions WHERE hub_id = ? AND key = ?").get(hubId, key)) continue;
      raise({
        key, source: "schedule", botId: slot.bot_id, taskId: slot.task_id, title: slot.title.slice(ASK_SLOT_PREFIX.length),
        summary: `${slot.why} ${slot.details}`, askedAt: slot.created_at, dueAt: iso(Date.parse(slot.scheduled_at) + ASK_AHEAD_MS),
      }, nowMs);
    }
  }

  // -- Reading -------------------------------------------------------------

  const wordsOf = (text: string): Set<string> => new Set(flat(text).toLowerCase().split(/[^\p{L}\p{N}]+/u).filter((word) => word.length >= 2 && !GENERIC.test(word)));
  /** Endings differ in many languages, so the start of a word is enough. */
  const common = (words: Set<string>, text: string): number => {
    const all = [...words];
    return [...wordsOf(text)].filter((word) => all.some((known) => known.startsWith(word) || word.startsWith(known))).length;
  };

  /** What people wrote since then, and how likely it is about this matter: 0 when nothing says so. */
  function said(about: { botId: string; taskId: number | null; title: string; text: string; asked?: PersonQuestionRow }, sinceMs: number, nowMs: number): Array<{ message: Message; score: number; quoted: boolean }> {
    const words = wordsOf(about.text);
    const title = wordsOf(about.title);
    const humans = [...deps.humanIds(), "dashboard"];
    const shownAt = about.asked?.last_shown_at ? Date.parse(about.asked.last_shown_at) : 0;
    return (db.query(
      `SELECT id, text, sent_at, room_id, reply_to_id FROM messages WHERE from_id IN (${marks(humans)}) AND COALESCE(from_kind, '') != 'system' AND sent_at > ?
          AND NOT EXISTS (SELECT 1 FROM human_approvals a WHERE a.decided_at = messages.unanswered_cleared_at)
        ORDER BY id DESC LIMIT 400`,
    ).all(...humans, iso(Math.max(sinceMs, nowMs - LOOKBACK_MS))) as Message[]).map((message) => {
      const at = Date.parse(message.sent_at);
      const near = message.room_id === `direct:${about.botId}` || (about.taskId !== null && message.room_id === `task:${about.taskId}`)
        || (shownAt > 0 && message.room_id === deps.homeRoomId && at >= shownAt && at <= shownAt + REPLY_MS);
      const answers = message.reply_to_id !== null && message.reply_to_id === about.asked?.shown_message_id;
      const shared = common(words, message.text) + common(title, message.text) * 2;
      // The same room or the same hour alone says nothing: most of it is about something else.
      return { message, quoted: answers, score: answers ? shared + 5 : shared ? shared + (near ? 2 : 0) : 0 };
    });
  }

  /** What the person decided and said since the question arose. Nothing older can be its answer. */
  function records(about: Parameters<typeof said>[0], sinceMs: number, nowMs: number): { payload: Record<string, unknown>; list: Source[] } {
    const zoneAt = (at: string) => local(Date.parse(at));
    const text = (value: string, max: number) => deps.redact(clip(value, max));
    const words = wordsOf(`${about.title} ${about.text}`);
    const title = wordsOf(about.title);
    const approvals = (db.query(
      "SELECT * FROM human_approvals WHERE status IN ('approved', 'rejected', 'revised') AND decided_at > ? ORDER BY id DESC LIMIT 300",
    ).all(iso(Math.max(sinceMs, nowMs - LOOKBACK_MS))) as ApprovalRow[])
      .map((card) => ({ card, shared: common(title, `${card.title} ${card.summary}`) ? common(words, `${card.title} ${card.summary}`) : 0 }))
      .map(({ card, shared }) => ({ card, score: shared ? shared + (card.requester_id === about.botId ? 1 : 0) : 0 }))
      .filter((entry) => entry.score >= 2).sort((a, b) => b.score - a.score || b.card.id - a.card.id).slice(0, 10)
      .map(({ card }) => ({
        by: card.requester_id,
        view: { ref: `approval-${card.id}`, at: zoneAt(card.decided_at!), title: text(card.title, 140), about: text(card.summary, 260), answer: answerOf(card) },
      }));
    const messages = said(about, sinceMs, nowMs).filter((entry) => entry.score >= 2).sort((a, b) => b.score - a.score || b.message.id - a.message.id).slice(0, 12)
      .sort((a, b) => a.message.id - b.message.id)
      .map(({ message, quoted }) => ({ quoted, view: { ref: `said-${message.id}`, at: zoneAt(message.sent_at), text: text(message.text, 400), ...(quoted ? { quotes_the_question: true } : {}) } }));
    const task = about.taskId === null ? null
      : db.query("SELECT title, status, latest_update FROM tasks WHERE id = ?").get(about.taskId) as { title: string; status: string; latest_update: string | null } | null;
    return {
      payload: {
        decided: approvals.map((row) => row.view), person_said: messages.map((row) => row.view),
        ...(task ? { task: { title: text(task.title, 140), status: task.status, latest: text(task.latest_update ?? "", 300) } } : {}),
      },
      list: [
        // The answer is what settles it, not what was asked.
        ...approvals.map(({ view, by }) => ({ ref: view.ref, text: view.answer, by })),
        ...messages.map(({ view, quoted }) => ({ ref: view.ref, text: view.text, quoted })),
      ],
    };
  }

  /** One matter for HubBot to read: the record, what the person said since, and what is being asked already. */
  function look(mark: { bot_id: string; task_id: number | null; since: string; topic: string; text: string; status?: string }, own: number[], nowMs: number, again?: PersonQuestionRow, without: number[] = []) {
    const topic = deps.redact(clip(mark.topic, 160));
    const text = deps.redact(clip(mark.text, 1_200));
    const found = records({ botId: mark.bot_id, taskId: mark.task_id, title: mark.topic, text: mark.text, asked: again }, Date.parse(mark.since) || 0, nowMs);
    const others = openRows("AND state = 'open'").filter((row) => row.id !== again?.id && !without.includes(row.id)).slice(-40);
    const tied = new Set(openRows("AND approval_id IS NOT NULL").map((row) => row.approval_id));
    const cards = again ? [] : (db.query("SELECT * FROM human_approvals WHERE status = 'pending' AND vault_lease_meta_json IS NULL ORDER BY id DESC LIMIT 20").all() as ApprovalRow[])
      .filter((card) => !tied.has(card.id));
    return {
      list: [{ ref: "mark", text: `${topic}\n${text}` }, ...found.list],
      others: new Set(others.map((row) => row.id)),
      cards: new Set(cards.map((card) => card.id)),
      payload: {
        mode: again ? "again" : "new",
        now: local(nowMs),
        time_zone: deps.timeZone(),
        mark: { ref: "mark", bot: mark.bot_id ? deps.peerLabel(mark.bot_id) : "", at: local(Date.parse(mark.since) || nowMs), topic, ...(mark.status ? { status: mark.status } : {}), text },
        ...(again ? { asked: { title: again.title, question: again.question || again.situation, times: again.shown_count } } : {}),
        ...found.payload,
        open_questions: [
          ...others.map((row) => ({ id: `question-${row.id}`, title: row.title, question: clip(row.question, 160), ...(own.includes(row.id) ? { from_this_record: true } : {}) })),
          ...cards.map((card) => ({ id: `card-${card.id}`, title: deps.redact(clip(card.title, 140)), question: deps.redact(clip(card.summary, 160)) })),
        ],
      },
    };
  }

  /** Reads the answer. What the records do not carry is dropped. */
  function parse(raw: unknown[], { list, others, cards }: ReturnType<typeof look>, nowMs: number): Item[] {
    const out: Item[] = [];
    for (const entry of raw.slice(0, MAX_ITEMS)) {
      if (!entry || typeof entry !== "object") continue;
      const row = entry as Record<string, unknown>;
      const line = (name: string, max: number) => deps.redact(clip(typeof row[name] === "string" ? row[name] as string : "", max));
      const verdict = row.verdict;
      if (verdict !== "ask" && verdict !== "settled" && verdict !== "internal" && verdict !== "same") continue;
      const quote = deps.redact(flat(typeof row.quote === "string" ? row.quote : ""));
      const source = list.find((item) => item.ref === row.ref);
      // "Settled" ends a question, so it needs the person's words: not the mark that says it is open.
      if (verdict === "settled" && (!source || row.ref === "mark" || quote.length < 2 || !flat(source.text).includes(quote))) continue;
      // A bare "yes" is an answer only where it is plain what it answers.
      if (verdict === "settled" && source!.by === undefined && !source!.quoted && !wordsOf(quote).size) continue;
      const [, kind, number] = /^(question|card)-(\d+)$/.exec(typeof row.same_as === "string" ? row.same_as.trim() : "") ?? [];
      const same = kind === "question" && others.has(Number(number)) ? { question: Number(number) } : kind === "card" && cards.has(Number(number)) ? { card: Number(number) } : {};
      if (verdict === "same" && same.question === undefined && same.card === undefined) continue;
      const options = [...new Set((Array.isArray(row.options) ? row.options : []).filter((option): option is string => typeof option === "string").map((option) => deps.redact(clip(option, 60))).filter(Boolean))].slice(0, 4);
      const item: Item = {
        verdict, ref: String(row.ref ?? ""), quote, same, title: line("title", 120), question: line("question", 300), situation: line("situation", 400),
        options: options.length >= 2 ? options : [], recommend: line("recommend", 60), reason: line("reason", 160),
        due: dueFrom(row, list, nowMs),
      };
      if ((verdict === "ask" || verdict === "internal") && (!item.title || !item.question)) continue;
      if (item.options.length && !item.options.includes(item.recommend)) item.recommend = "";
      out.push(item);
    }
    return out;
  }

  /** A deadline counts only when its words stand in the record. */
  function dueFrom(row: Record<string, unknown>, list: Source[], nowMs: number): string {
    const when = /^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}))?$/.exec(typeof row.due === "string" ? row.due.trim() : "");
    const quote = flat(typeof row.due_quote === "string" ? row.due_quote : "");
    if (!when || quote.length < 2 || !/\d/.test(quote) || !list.some((item) => flat(item.text).includes(quote))) return "";
    const at = deps.toUtc(when[1]!, when[2] ?? "23:59", deps.timeZone());
    const ms = at ? Date.parse(at) : Number.NaN;
    return Number.isFinite(ms) && ms < nowMs + HORIZON_MS ? iso(ms) : "";
  }

  const fields = (item: Item): Partial<PersonQuestionRow> => ({
    title: item.title, question: item.question, situation: item.situation, options_json: JSON.stringify(item.options), recommend: item.recommend, reason: item.reason,
  });

  async function ask(payload: Record<string, unknown>, key: string, nowMs: number): Promise<unknown[] | null> {
    const raw = await deps.read(payload).catch(() => null);
    db.run("INSERT INTO person_question_looks (hub_id, at, key, ok) VALUES (?, ?, ?, ?)", [hubId, iso(nowMs), key, raw ? 1 : 0]);
    return raw;
  }

  const looksToday = (nowMs: number, prefix = ""): number =>
    Number((db.query("SELECT COUNT(*) AS n FROM person_question_looks WHERE hub_id = ? AND at >= ? AND substr(key, 1, ?) = ?")
      .get(hubId, iso(nowMs - DAY_MS), prefix.length, prefix) as { n: number }).n);
  /** Failed looks use up the day's share as well, so a model that is down is not asked every minute. Shortly before a briefing it rests only briefly. */
  function isResting(nowMs: number, briefly: boolean): boolean {
    const last = db.query("SELECT at, ok FROM person_question_looks WHERE hub_id = ? ORDER BY id DESC LIMIT 8").all(hubId) as Array<{ at: string; ok: number }>;
    const answered = last.findIndex((look) => look.ok === 1);
    const failed = answered < 0 ? last.length : answered;
    const step = failed - FAILURES_TO_REST + 1;
    return step > 0 && retryAt(briefly ? Math.min(step, 2) : step, Date.parse(last[0]!.at)) > iso(nowMs);
  }
  const retryAt = (attempts: number, nowMs: number): string => iso(nowMs + Math.min(RETRY_MAX_MS, RETRY_BASE_MS * 2 ** Math.max(0, attempts - 1)));

  /** The person's words settled it. The waiting bot is shown them, and judges for itself. */
  function passOn(botId: string, what: string, item: Item, list: Source[]): void {
    const source = list.find((entry) => entry.ref === item.ref);
    // On its own request the bot heard the answer already.
    if (!source || source.by === botId || !deps.isBot(botId)) return;
    const words = source.by === undefined ? `"${clip(item.quote, 300)}"` : `승인 요청 #${item.ref.slice("approval-".length)}에 "${clip(source.text, 300)}"`;
    deps.tellBot(botId, `[결정 전달] "${clip(what, 120)}"에 대해 대표님이 이미 답하셨습니다: ${words}\n이 말씀이 답이 되는지 확인하고 원장을 고친 뒤 이어 가 주세요. 돈, 삭제, 외부 발송·발행, 배포가 필요하면 승인 요청을 따로 올려 주세요.`);
  }

  /** Small things among the bots stay there, when HubBot may leave them there. */
  async function leftToBots(botId: string, item: Item): Promise<boolean> {
    if (item.verdict !== "internal" || !deps.isBot(botId)) return false;
    const clear = await deps.mayLeaveToBots(`봇에게 맡기기: ${item.title}`, `${item.title}\n${item.question}\n${item.situation}\n${item.options.join("\n")}`).catch(() => null);
    return clear === true;
  }

  const LEFT = "봇에게 맡김";
  const leave = (botId: string, item: Item): void => deps.tellBot(botId,
    `[허브봇] "${item.title}"은 대표님께 여쭙지 않고 맡은 범위 안에서 정하셔도 됩니다.${item.recommend ? ` 추천은 "${item.recommend}"입니다.` : ""} 정한 내용을 원장에 적어 주세요. 돈, 삭제, 외부 발송·발행, 배포, 비밀값, 설치가 필요하면 하지 말고 승인 요청을 올려 주세요.`);

  /** What this one is said to repeat ended while HubBot was reading, so the matter is read again. */
  const isGone = (item: Item): boolean => (item.same.question !== undefined && !["new", "open"].includes(get(item.same.question)?.state ?? ""))
    || (item.same.card !== undefined && cardOf(item.same.card)?.status !== "pending");

  const isNew = (row: PersonQuestionRow): boolean => row.state === "new";
  /** Open in the raiser's own words, and nobody has seen it: better words may still replace them. */
  const isUnread = (row: PersonQuestionRow): boolean => row.state === "open" && row.attempts >= MAX_ATTEMPTS && row.shown_count === 0 && row.approval_id === null
    && !db.query("SELECT 1 FROM person_questions WHERE hub_id = ? AND follows = ?").get(hubId, row.id);

  type Mark = { fingerprint: string; attempts: number; next_at: string };
  const markOf = (key: string): Mark | null => db.query("SELECT * FROM person_question_marks WHERE hub_id = ? AND key = ?").get(hubId, key) as Mark | null;
  const saveMark = (key: string, print: string, ledgerId: number, attempts: number, nextAt: string): void => {
    db.run(`INSERT INTO person_question_marks (hub_id, key, fingerprint, ledger_id, attempts, next_at) VALUES (?, ?, ?, ?, ?, ?)
      ON CONFLICT(hub_id, key) DO UPDATE SET fingerprint = excluded.fingerprint, ledger_id = excluded.ledger_id, attempts = excluded.attempts, next_at = excluded.next_at`,
      [hubId, key, print, ledgerId, attempts, nextAt]);
  };

  /** Marked records whose words nobody has read yet. The ones that were given up for now come last. */
  function unreadMarks(nowMs: number): Array<{ row: LedgerRow; key: string; print: string; mark: Mark | null; gaveUp: boolean }> {
    return markedLedger().filter((row) => !isOver(row.status) && row.updated_at <= iso(nowMs - settings.settleMs)).map((row) => {
      const [key, print] = [ledgerKey(row), fingerprint(row)];
      // Looks at what it said before count for nothing: a record with new words starts afresh.
      const known = markOf(key);
      const mark = known?.fingerprint === print ? known : null;
      return { row, key, print, mark, gaveUp: (mark?.attempts ?? 0) >= MAX_ATTEMPTS };
    }).filter(({ mark }) => !mark || mark.next_at !== "")
      .sort((a, b) => Number(a.gaveUp) - Number(b.gaveUp));
  }

  /** One look at a marked record of the ledger. */
  async function readLedger(nowMs: number): Promise<boolean> {
    const mayRetry = looksToday(nowMs) < MAX_LOOKS_WITH_UNREAD;
    for (const { row, key, print, mark, gaveUp } of unreadMarks(nowMs)) {
      // Given up for now: once the person has seen the bot's words they stay, and a second reading would only double them.
      if (gaveUp ? !mayRetry || mark!.next_at > iso(nowMs) || !openOf(key).every(isUnread) : mark && mark.next_at > iso(nowMs)) continue;
      const unread = openOf(key).filter(isUnread).map((item) => item.id);
      const own = openOf(key).filter((item) => !unread.includes(item.id));
      const seen = look({
        bot_id: row.bot_id, task_id: row.task_id, since: own[0]?.created_at ?? row.created_at, topic: row.topic, status: row.status,
        text: `${row.summary}\n다음: ${row.next_action}`,
      }, own.map((item) => item.id), nowMs, undefined, unread);
      const raw = await ask(seen.payload, key, nowMs);
      const attempts = raw ? 0 : (mark?.attempts ?? 0) + 1;
      const failed = !raw && attempts < MAX_ATTEMPTS;
      const items = raw ? parse(raw, seen, nowMs) : [];
      const left = new Set<Item>();
      for (const item of items) if (await leftToBots(row.bot_id, item)) left.add(item);
      const now = markedRow(row.id);
      // Changed while HubBot was reading: the next look sees it as it is now.
      if (!now || fingerprint(now) !== print || items.some(isGone) || unread.some((id) => !isUnread(get(id)!))) return true;
      db.transaction(() => {
        saveMark(key, print, row.id, Math.min(attempts, MAX_ATTEMPTS), failed ? retryAt(attempts, nowMs) : raw ? "" : iso(nowMs + UNREAD_AGAIN_MS));
        if (raw) for (const id of unread) db.run("DELETE FROM person_questions WHERE hub_id = ? AND id = ?", [hubId, id]);
        if (raw || (!failed && !unread.length)) applyLedger(row, key, own, items, left, nowMs, raw !== null);
      })();
      // Told once the records stand.
      for (const item of items) {
        if (left.has(item)) leave(row.bot_id, item);
        else if (item.verdict === "settled") passOn(row.bot_id, item.title || row.topic, item, seen.list);
      }
      return true;
    }
    return false;
  }

  /** The model is down or the day's looks are used up: the briefing still asks, in the bot's own words. */
  function openUnreadMarks(nowMs: number): void {
    for (const { row, key, print } of unreadMarks(nowMs - HOUR_MS)) {
      if (openOf(key).length || db.query("SELECT 1 FROM person_questions WHERE hub_id = ? AND key = ? AND follows IS NOT NULL").get(hubId, key)) continue;
      saveMark(key, print, row.id, MAX_ATTEMPTS, iso(nowMs + UNREAD_AGAIN_MS));
      applyLedger(row, key, [], [], new Set(), nowMs, false);
    }
  }

  /** Turns what HubBot read in a record into open questions. */
  function applyLedger(row: LedgerRow, key: string, own: PersonQuestionRow[], items: Item[], left: Set<Item>, nowMs: number, wasRead: boolean): void {
    // What it shared with others is read anew.
    db.run("DELETE FROM person_questions WHERE hub_id = ? AND key = ? AND follows IS NOT NULL", [hubId, key]);
    const base = { source: "ledger" as const, bot_id: row.bot_id, task_id: row.task_id, state: "open" as const, read_at: iso(nowMs), created_at: row.created_at };
    const taken = new Set(own.map((item) => item.key));
    const nextKey = (): string => {
      let part = 1;
      while (taken.has(part === 1 ? key : `${key}\n${part}`)) part += 1;
      const free = part === 1 ? key : `${key}\n${part}`;
      taken.add(free);
      return free;
    };
    let kept = own.length;
    let ended = "";
    for (const item of items) {
      if (item.same.question !== undefined) {
        const other = get(item.same.question)!;
        if (item.due && item.due !== other.due_at && own.some((entry) => entry.id === other.id)) save(other.id, { due_at: item.due });
        // Another bot asks the same: its question speaks for both, and this mark waits with it.
        if (!own.some((entry) => entry.id === other.id)) {
          insert({ ...base, key, title: deps.redact(clip(row.topic, 120)), state: "settled", outcome: `질문 #${other.id}과 같은 일`, closed_at: iso(nowMs), told: 1, follows: other.id }, nowMs);
          kept += 1;
        }
      } else if (item.same.card !== undefined) {
        const card = cardOf(item.same.card)!;
        insert({ ...base, key: nextKey(), title: card.title, question: clip(card.summary, 200) || card.title, situation: clip(row.summary, 400), due_at: item.due, approval_id: card.id }, nowMs);
        kept += 1;
      } else if (item.verdict === "settled") {
        ended ||= `이미 정해짐: ${clip(item.quote, 160)}`;
      } else if (left.has(item)) {
        insert({ ...base, ...fields(item), key: `${key}:left`, state: "settled", outcome: LEFT, closed_at: iso(nowMs), told: 1 }, nowMs);
        ended ||= "허브봇이 담당 봇에게 맡김";
      } else {
        insert({ ...base, ...fields(item), key: nextKey(), due_at: item.due, minor: item.verdict === "internal" ? 1 : 0 }, nowMs);
        kept += 1;
      }
    }
    // Nothing usable came back. A question in the bot's own words is better than none.
    if (!kept && !ended) {
      insert({ ...base, key: nextKey(), title: deps.redact(clip(row.topic, 120)), situation: deps.redact(clip(row.summary, 400)), question: deps.redact(clip(row.next_action || row.summary, 300)), attempts: wasRead ? 0 : MAX_ATTEMPTS }, nowMs);
    } else if (!kept) {
      deps.clearMark(row.id, ended);
    }
  }

  /** Withdraws the card that was laid down here, never a bot's own. */
  function takeCardBack(row: PersonQuestionRow): void {
    if (row.own_card !== 1 || row.approval_id === null) return;
    deps.cancelCard(row.approval_id, "질문을 고쳐 다시 여쭙니다");
    save(row.id, { approval_id: null, own_card: 0 });
  }

  /** A question from another module that still has to be put into words. */
  async function readNew(nowMs: number, wanted: (item: PersonQuestionRow) => boolean): Promise<boolean> {
    const row = openRows("AND source NOT IN ('ledger', 'approval', 'task') AND retry_at <= ?", iso(nowMs)).find(wanted);
    if (!row) return false;
    const seen = look({ bot_id: row.bot_id, task_id: row.task_id, since: row.created_at, topic: row.title, text: row.raised || row.situation }, [], nowMs, undefined, [row.id]);
    const raw = await ask(seen.payload, row.key, nowMs);
    const item = raw ? parse(raw, seen, nowMs)[0] : undefined;
    const left = item ? await leftToBots(row.bot_id, item) : false;
    const fresh = get(row.id);
    // Answered while HubBot was reading: the next tick closes it with that answer.
    if (fresh?.state !== row.state || (row.state === "open" && !isUnread(fresh)) || (fresh.approval_id !== null && cardOf(fresh.approval_id)?.status !== "pending") || (item && isGone(item))) return true;
    const attempts = row.attempts + 1;
    if (!raw && attempts < MAX_ATTEMPTS) {
      save(row.id, { attempts, retry_at: retryAt(attempts, nowMs) });
      return true;
    }
    const open = { state: "open" as const, attempts: 0, retry_at: "", read_at: iso(nowMs) };
    if (!raw) {
      save(row.id, { state: "open", attempts: MAX_ATTEMPTS, retry_at: iso(nowMs + UNREAD_AGAIN_MS), read_at: iso(nowMs) });
    } else if (!item) {
      save(row.id, open);
    } else if (item.same.question !== undefined) {
      const other = get(item.same.question)!;
      db.transaction(() => {
        if (row.due_at && (!other.due_at || row.due_at < other.due_at)) save(other.id, { due_at: row.due_at });
        close(fresh, "settled", `질문 #${other.id}과 같은 일`, nowMs);
        save(row.id, { follows: other.id });
      })();
    } else if (item.same.card !== undefined) {
      const card = item.same.card;
      db.transaction(() => {
        takeCardBack(fresh);
        save(row.id, { ...open, approval_id: card });
      })();
    } else if (item.verdict === "settled") {
      close(fresh, "settled", `이미 정해짐: ${item.quote}`, nowMs);
      passOn(row.bot_id, row.title, item, seen.list);
    } else if (left) {
      close(fresh, "settled", LEFT, nowMs);
      leave(row.bot_id, item);
    } else {
      // A card nobody has been shown yet is laid down again with the new words.
      db.transaction(() => {
        if (fresh.shown_count === 0) takeCardBack(fresh);
        save(row.id, { ...open, ...fields(item), due_at: row.due_at || item.due, minor: item.verdict === "internal" ? 1 : 0 });
      })();
    }
    return true;
  }

  /**
   * Did the person answer it somewhere in the meantime? Read again before a question
   * goes out, and when they wrote something that may be about it.
   */
  async function readAgain(nowMs: number, soon: Set<number>, onlySoon: boolean): Promise<boolean> {
    // What nobody could read yet is read as a new one.
    const readable = openRows("AND state = 'open' AND source NOT IN ('approval', 'task') AND retry_at <= ?", iso(nowMs)).filter((item) => item.source === "ledger" || !isUnread(item));
    const due = readable.find((item) => soon.has(item.id) && item.read_at < iso(nowMs - FRESH_MS));
    const row = due ?? (onlySoon || looksToday(nowMs, SAID_LOOK) >= MAX_SAID_LOOKS_PER_DAY ? undefined : readable.find((item) => {
      if (item.read_at > iso(nowMs - AGAIN_GAP_MS)) return false;
      const fresh = said({ botId: item.bot_id, taskId: item.task_id, title: item.title, text: item.question || item.situation, asked: item }, Date.parse(item.read_at || item.created_at), nowMs);
      return fresh.some((entry) => entry.score >= 3 && entry.message.sent_at <= iso(nowMs - settings.settleMs));
    }));
    if (!row) return false;
    const seen = look({ bot_id: row.bot_id, task_id: row.task_id, since: row.created_at, topic: row.title, text: `${row.situation}\n${row.question}` }, [], nowMs, row);
    const raw = await ask(seen.payload, due ? row.key : `${SAID_LOOK}${row.key}`, nowMs);
    const fresh = get(row.id);
    if (fresh?.state !== "open") return true;
    if (isUnread(fresh)) {
      // Whether or not this look got an answer, the record behind it still needs better words.
      save(row.id, raw ? { read_at: iso(nowMs) } : { retry_at: retryAt(2, nowMs) });
    } else if (!raw && fresh.attempts + 1 < MAX_ATTEMPTS) {
      // Without an answer nothing was read: what the person wrote still waits to be seen.
      save(row.id, { attempts: fresh.attempts + 1, retry_at: retryAt(fresh.attempts + 1, nowMs) });
      return true;
    } else {
      save(row.id, { read_at: iso(nowMs), attempts: 0, retry_at: "" });
    }
    const item = raw ? parse(raw, seen, nowMs)[0] : undefined;
    if (item?.verdict !== "settled") return true;
    close(fresh, "settled", `이미 정해짐: ${item.quote}`, nowMs, `이미 정해짐: ${item.quote}`);
    passOn(row.bot_id, row.title, item, seen.list);
    return true;
  }

  // -- Whose turn ----------------------------------------------------------

  /** Runs out before the briefing after this one: today or never. */
  const lastCall = (row: PersonQuestionRow, briefingAt: number): boolean => row.due_at !== "" && row.due_at < iso(briefingAt + DAY_MS + HOUR_MS);
  /** Asked often enough. From here on it is only named, until it is answered. */
  const isParked = (row: PersonQuestionRow): boolean => row.due_at === "" && row.shown_count >= MAX_SHOWN;

  /** What the briefing at this time asks, and how many have to wait for a later one. */
  function turn(briefingAt: number): { chosen: PersonQuestionRow[]; later: number } {
    const at = iso(briefingAt + HOUR_MS);
    const rested = iso(briefingAt - REST_MS);
    const ready = openRows().filter((row) => !isParked(row) && (!row.due_at || row.due_at > iso(briefingAt))
      && (lastCall(row, briefingAt) ? row.last_shown_at < rested : row.shown_count === 0 || row.next_at <= at));
    const rank = (row: PersonQuestionRow) => lastCall(row, briefingAt) ? 0
      : row.due_at && row.due_at < iso(briefingAt + 3 * DAY_MS) ? 1
      : row.minor ? 4
      : row.shown_count === 0 ? 2 : 3;
    // Never shown: the one that waited longest. Shown before: the one not seen for longest.
    const since = (row: PersonQuestionRow) => (rank(row) < 2 ? row.due_at : row.last_shown_at || row.created_at);
    ready.sort((a, b) => rank(a) - rank(b) || (since(a) < since(b) ? -1 : since(a) > since(b) ? 1 : a.id - b.id));
    const chosen = ready.filter((row, index) => rank(row) === 0 || index < MAX_PER_BRIEFING);
    return { chosen, later: ready.length - chosen.length };
  }

  /** What the briefing of the next hour will ask. */
  function aboutToShow(nowMs: number): Set<number> {
    const briefingAt = deps.nextBriefingAt();
    return new Set(briefingAt !== null && briefingAt - nowMs <= HOUR_MS ? turn(briefingAt).chosen.map((row) => row.id) : []);
  }

  /** When a question that was just shown comes back. */
  function comesBack(row: PersonQuestionRow, shownCount: number, nowMs: number): string {
    const days = !row.due_at && shownCount >= MAX_SHOWN ? PARKED_DAYS : AGAIN_DAYS[Math.min(shownCount, AGAIN_DAYS.length) - 1]!;
    const times = [nowMs + days * DAY_MS];
    if (row.due_at) times.push(...DAYS_BEFORE_DUE.map((before) => Date.parse(row.due_at) - before * DAY_MS).filter((ms) => ms > nowMs + REST_MS));
    // A little early, so that the briefing at the same hour still takes it.
    return iso(Math.min(...times) - 2 * HOUR_MS);
  }

  function shown(row: PersonQuestionRow, messageId: number, nowMs: number): void {
    const count = row.shown_count + 1;
    save(row.id, {
      shown_count: count, last_shown_at: iso(nowMs), shown_message_id: messageId, next_at: comesBack(row, count, nowMs),
    });
  }

  function layCard(row: PersonQuestionRow): number | null {
    if (row.approval_id !== null || row.card === 0) return row.approval_id;
    const due = dueLabel(row);
    return db.transaction(() => {
      const id = deps.openCard({
        botId: row.bot_id, taskId: row.task_id, title: row.title, options: JSON.parse(row.options_json) as string[],
        summary: [row.question, row.situation, row.recommend ? `추천: ${row.recommend}${row.reason ? ` (${row.reason})` : ""}` : "", due ? `기한: ${due}` : ""].filter(Boolean).join("\n"),
      });
      if (id !== null) save(row.id, { approval_id: id, own_card: 1 });
      return id;
    })();
  }

  /** What the last prepared briefing says beside its items, until it went out. */
  let preparedAt = 0;
  let note: { text: string; ended: number[]; parked: number[] } = { text: "", ended: [], parked: [] };

  /**
   * Called when the daily briefing collects what it has to say: puts this turn's
   * questions in its queue. `briefingNote` is what code adds to the post.
   */
  function intoBriefing(nowMs = Date.now()): void {
    if (!on) return;
    preparedAt = nowMs;
    collect(nowMs);
    openUnreadMarks(nowMs);
    expire(nowMs);
    const { chosen, later } = turn(nowMs);
    const keep = new Set(chosen.map((row) => row.id));
    for (const row of openRows()) if (!keep.has(row.id)) deps.dropBriefing(`${PERSON_QUESTION_KEY}${row.id}`);
    for (const [index, row] of chosen.entries()) {
      const approvalId = layCard(row);
      deps.queueBriefing({
        key: `${PERSON_QUESTION_KEY}${row.id}`, botId: row.bot_id || null, title: `${approvalId === null ? "" : `[승인 #${approvalId}] `}${clip(row.title, 80)}`,
        summary: wording(row, dueLabel(row), SUMMARY_MAX, row.shown_count > 0 ? `${row.shown_count + 1}번째 여쭙니다.` : ""),
        // The queue lists what runs out first, which keeps this order.
        expiresAt: nowMs + DAY_MS + index * MINUTE_MS,
      });
    }
    const ended = db.query("SELECT * FROM person_questions WHERE hub_id = ? AND state = 'expired' AND told = 0 ORDER BY id").all(hubId) as PersonQuestionRow[];
    const parked = openRows("AND next_at <= ?", iso(nowMs + HOUR_MS)).filter(isParked);
    // Only what is named counts as told. The others are named by the next briefing.
    const names = (rows: PersonQuestionRow[]) => `${rows.slice(0, MAX_NAMED).map((row) => clip(row.title, 40)).join(", ")}${rows.length > MAX_NAMED ? ` 외 ${rows.length - MAX_NAMED}건` : ""}`;
    note = {
      ended: ended.slice(0, MAX_NAMED).map((row) => row.id),
      parked: parked.slice(0, MAX_NAMED).map((row) => row.id),
      text: [
        later ? `여쭐 것이 ${later}건 더 있습니다. 다음 브리핑에서 차례로 여쭙겠습니다.` : "",
        ended.length ? `답을 받지 못한 채 기한이 지나 닫은 것: ${names(ended)}.` : "",
        parked.length ? `아직 답을 기다리는 것: ${names(parked)}. 이제 필요 없으면 말씀해 주세요.` : "",
      ].filter(Boolean).join("\n"),
    };
  }

  /** The briefing went out with these items. */
  function wasShown(keys: string[], messageId: number, nowMs = Date.now()): void {
    if (!on) return;
    db.transaction(() => {
      for (const key of keys) {
        const row = key.startsWith(PERSON_QUESTION_KEY) ? get(Number(key.slice(PERSON_QUESTION_KEY.length))) : null;
        if (row) shown(row, messageId, nowMs);
      }
    })();
  }

  /** The briefing went out with the note, whether or not it had any items. */
  function noteWasShown(nowMs = Date.now()): void {
    if (!on) return;
    db.transaction(() => {
      for (const id of note.ended) save(id, { told: 1 });
      for (const id of note.parked) save(id, { next_at: iso(nowMs + PARKED_DAYS * DAY_MS - 2 * HOUR_MS) });
    })();
    note = { text: "", ended: [], parked: [] };
  }

  // -- Time ----------------------------------------------------------------

  function expire(nowMs: number): void {
    for (const row of openRows("AND due_at != '' AND due_at <= ?", iso(nowMs))) {
      const outcome = `답을 받지 못한 채 기한(${dueLabel(row)})이 지남`;
      close(row, "expired", outcome, nowMs, `${outcome}: ${row.title}`);
      if (deps.isBot(row.bot_id)) {
        deps.tellBot(row.bot_id, `[허브봇] 대표님께 여쭙던 "${row.title}"을 닫았습니다. ${outcome}. 승인된 것이 아니니 진행하지 말고, 아직 필요한 일이면 새 기한과 함께 원장에 다시 적어 주세요.`);
      }
    }
  }

  /** Only for what the next briefing would be too late for, and never at night. A hub without a briefing has no other way. */
  function ringIfLate(nowMs: number): void {
    const hour = Number(local(nowMs).slice(11, 13));
    // A briefing that is being written right now may hold the very question.
    if (nowMs - preparedAt < BRIEFING_WRITE_MS) return;
    if (!settings.ring || hour < RING_FROM_HOUR || hour >= RING_UNTIL_HOUR) return;
    const briefingAt = deps.nextBriefingAt();
    const rung = Number((db.query("SELECT COUNT(*) AS n FROM person_questions WHERE hub_id = ? AND rang_at >= ?").get(hubId, iso(nowMs - DAY_MS)) as { n: number }).n);
    const late = briefingAt === null ? turn(nowMs).chosen : openRows("AND due_at != '' AND rang_at = ''")
      .filter((row) => {
        const due = Date.parse(row.due_at);
        if (due <= nowMs || due >= briefingAt) return false;
        // What runs out at night has to be asked in the evening.
        const night = Number(local(due).slice(11, 13)) < RING_FROM_HOUR + 1;
        const lastHours = nowMs >= due - LAST_HOURS_MS - (night ? 8 * HOUR_MS : 0);
        return row.shown_count === 0 || (lastHours && row.last_shown_at < iso(nowMs - 2 * HOUR_MS));
      })
      .sort((a, b) => (a.due_at < b.due_at ? -1 : 1));
    // One that nobody has read yet gets its words first, unless nobody can read it.
    const ready = late.filter((row) => row.state === "open" || row.attempts > 0 || !deps.isReady());
    for (const row of ready.slice(0, Math.max(0, MAX_RINGS_PER_DAY - rung))) {
      const approvalId = layCard(row);
      const messageId = deps.ring(`[결정 필요] ${row.title}${approvalId === null ? "" : ` (승인 #${approvalId})`}\n${wording(row, dueLabel(row), 600)}`);
      if (messageId === null) continue;
      save(row.id, { rang_at: iso(nowMs) });
      shown(get(row.id)!, messageId, nowMs);
    }
  }

  async function tick(nowMs = Date.now()): Promise<void> {
    if (!on || running) return;
    running = true;
    try {
      collect(nowMs);
      expire(nowMs);
      const looks = looksToday(nowMs);
      const soon = aboutToShow(nowMs);
      if (deps.isReady() && looks < MAX_LOOKS_PER_DAY + MAX_SHOWING_LOOKS && !isResting(nowMs, soon.size > 0)) {
        // One look at a time: what goes out soon first, then what nobody has read yet.
        if (looks < MAX_LOOKS_PER_DAY) await readAgain(nowMs, soon, false) || await readNew(nowMs, isNew) || await readLedger(nowMs)
          || (looks < MAX_LOOKS_WITH_UNREAD && await readNew(nowMs, isUnread));
        else await readAgain(nowMs, soon, true) || await readNew(nowMs, (row) => soon.has(row.id) && (isNew(row) || isUnread(row)));
      }
      ringIfLate(Date.now());
      db.run("DELETE FROM person_question_looks WHERE hub_id = ? AND at < ?", [hubId, iso(nowMs - 7 * DAY_MS)]);
      db.run(`DELETE FROM person_questions WHERE hub_id = ? AND NOT (${OPEN}) AND told = 1 AND closed_at < ?`, [hubId, iso(nowMs - KEEP_MS)]);
    } finally {
      running = false;
    }
  }

  return {
    on,
    raise,
    settle,
    intoBriefing,
    briefingNote: () => note.text,
    noteWasShown,
    wasShown,
    tick,
    /** For the status page and the self-audit. */
    report: () => {
      const rows = openRows();
      return {
        enabled: on,
        open: rows.length,
        never_shown: rows.filter((row) => row.shown_count === 0).length,
        parked: rows.filter(isParked).length,
        waiting: rows.map((row) => ({
          id: row.id, title: row.title, bot: row.bot_id ? deps.peerLabel(row.bot_id) : "", due: row.due_at || null, approval_id: row.approval_id,
          shown_count: row.shown_count, last_shown_at: row.last_shown_at || null, since: row.created_at,
        })),
        ended_without_answer: Number((db.query("SELECT COUNT(*) AS n FROM person_questions WHERE hub_id = ? AND state = 'expired'").get(hubId) as { n: number }).n),
      };
    },
    start: () => {
      if (!on || timer) return;
      timer = setInterval(() => void tick().catch((error) => console.warn("[person-questions]", error instanceof Error ? error.message : String(error))), settings.tickMs);
      timer.unref?.();
    },
    stop: () => {
      if (timer) clearInterval(timer);
      timer = null;
    },
  };
}

export type PersonQuestions = ReturnType<typeof createPersonQuestions>;
