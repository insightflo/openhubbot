// Schedule follow-ups: puts the next checks and deadlines that bots report on
// the schedule.
//
// HubBot may register them while it reads a report, but it reads many things in
// that turn and sometimes leaves a date as plain text in the ledger. This look
// comes a few minutes later. It hands HubBot (Rust `/internal/schedule-followups`,
// no tools) one bot's new reports and ledger rows next to the slots that already
// stand, and asks what is missing.
//
// The model only answers. This module decides what an answer may change:
//   - `add`: a dated next step of the bot's own work becomes a slot. A deadline
//     also gets a check one day ahead, or the wake-up would leave no time.
//   - `move` and `over` touch only slots made here that nobody changed since.
//   - `ask`, and any change to somebody else's slot, waits for the daily
//     briefing, once.
//   - The same moment is never handled twice, even when a report repeats it or a
//     person deleted the slot.
//
// Times are local wall-clock times in the answer. The conversion happens here.
// Runtime dependencies are injected, so this module never imports the broker.

import type { Database } from "bun:sqlite";

export const FOLLOWUP_SOURCE = "report_followup";

const MINUTE_MS = 60_000;
const DAY_MS = 24 * 60 * MINUTE_MS;
const LOOKBACK_MS = 2 * DAY_MS;
const HORIZON_MS = 366 * DAY_MS;
/** Too close to register: the bot is already on it. */
const MIN_LEAD_MS = 10 * MINUTE_MS;
const SAME_TIME_MS = 5 * MINUTE_MS;
/** A provider that is down or over its limit must not cost a deadline: about five hours of tries. */
const RETRY_BASE_MS = 5 * MINUTE_MS;
const RETRY_MAX_MS = 60 * MINUTE_MS;
const MAX_ATTEMPTS = 8;
/** Kept small: a long read makes the LLM slow enough to time out. A backlog takes several looks. */
const MAX_REPORTS = 6;
const MAX_LEDGER = 3;
/** After a look without an answer, the next one reads less. */
const RETRY_REPORTS = 2;
const RETRY_LEDGER = 1;
const MAX_ITEMS = 8;
const MAX_ADDS_PER_DAY = 10;
/** A decision due later than this is not asked now. It gets a slot a week before the date instead. */
const ASK_NOW_MS = 14 * DAY_MS;
const ASK_AHEAD_MS = 7 * DAY_MS;
const SLOT_MIN = 15;
/** Used when a report names a day but no hour. */
const CHECK_HOUR = "10:00";
const DEADLINE_HOUR = "18:00";

type SlotStatus = "pending" | "done" | "hold" | "deferred";

export interface FollowupSlot {
  id: number;
  bot_id: string;
  theme: string;
  title: string;
  details: string;
  scheduled_at: string;
  status: SlotStatus;
  task_id: number | null;
  source: string;
  created_by: string;
  updated_by: string;
}

export interface ScheduleFollowupDeps {
  db: Database;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** Returns the raw `items` array, or null when no answer came. */
  askHubBot: (bot: Record<string, unknown>) => Promise<unknown[] | null>;
  listBots: () => Array<{ id: string; name: string }>;
  humanIds: () => string[];
  timeZone: () => string;
  toUtc: (localDate: string, timeOfDay: string, timeZone: string) => string | null;
  redact: (text: string) => string;
  /** Both write through the normal schedule path, as HubBot. */
  createSlot: (body: Record<string, unknown>) => FollowupSlot;
  updateSlot: (id: number, body: Record<string, unknown>) => void;
  /** Called once the writes are committed. */
  onSlotsChanged: (slots: Array<{ id: number; created: boolean }>) => void;
  queueBriefing: (item: { botId: string; title: string; summary: string; dedupKey: string; expiresAt: number }) => void;
  /** Takes back a question that still waits for a briefing. Does nothing when it was asked already. */
  dropQuestion: (dedupKey: string) => void;
  hubBotId: string;
  settings: { intervalMs: number; settleMs: number };
}

interface CursorRow {
  bot_id: string;
  message_id: number;
  state_at: string;
  state_id: number;
  attempts: number;
  next_at: string;
}

interface FollowupRow {
  id: number;
  bot_id: string;
  task_id: number | null;
  title: string;
  due_at: string;
  kind: string;
  outcome: string;
  slot_id: number | null;
  ahead_slot_id: number | null;
  created_at: string;
}

type Source = { ref: string; text: string };
type Look = {
  bot: { id: string; name: string };
  cursor: { message_id: number; state_at: string; state_id: number };
  sources: Source[];
  tasks: Map<number, { title: string }>;
  slots: Map<number, FollowupSlot>;
  payload: Record<string, unknown>;
};

type Item = {
  action: "add" | "ahead" | "move" | "over" | "ask";
  kind: "check" | "deadline";
  title: string;
  why: string;
  quote: string;
  dueMs: number;
  dayOnly: boolean;
  taskId: number | null;
  slotId: number | null;
};

function iso(ms: number): string {
  return new Date(ms).toISOString();
}

function flat(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function sameTitle(a: string, b: string): boolean {
  return flat(a).toLowerCase() === flat(b).toLowerCase();
}

function clip(text: string, max: number): string {
  const line = flat(text);
  return line.length <= max ? line : `${line.slice(0, max - 1)}…`;
}

/** Dates often stand at the end of a report, so keep both ends. */
function ends(text: string, head: number, tail: number): string {
  const line = flat(text);
  return line.length <= head + tail ? line : `${line.slice(0, head)} … ${line.slice(-tail)}`;
}

/** The time as the person's own clock shows it. */
export function localTime(isoTime: string, timeZone: string): string {
  if (!Number.isFinite(Date.parse(isoTime))) return isoTime;
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(new Date(isoTime));
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
}

function weekday(isoTime: string, timeZone: string): string {
  return new Intl.DateTimeFormat("ko-KR", { timeZone, weekday: "long" }).format(new Date(isoTime));
}

function utcOffset(ms: number, timeZone: string): string {
  const name = new Intl.DateTimeFormat("en-US", { timeZone, timeZoneName: "longOffset" })
    .formatToParts(new Date(ms)).find((item) => item.type === "timeZoneName")?.value ?? "";
  return name.replace("GMT", "") || "+00:00";
}

/** HubBot often puts the label in the title itself. Never show it twice. */
function labelled(label: string, title: string, max: number): string {
  const plain = flat(title).replace(/^(?:(?:대표님께 여쭙기|마감 하루 전 점검|마감)\s*:\s*)+/, "");
  return clip(plain ? `${label}: ${plain}` : label, max);
}

const WHEN = /^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(Z|UTC|[+-]\d{2}:\d{2})?)?$/i;

function questionKey(botId: string, dueAt: string, slotId: number | null, taskId: number | null): string {
  return `schedule-followup:${botId}:${dueAt}:${slotId ?? taskId ?? ""}`;
}

export function ensureScheduleFollowupSchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS schedule_followup_cursors (
    bot_id TEXT PRIMARY KEY,
    message_id INTEGER NOT NULL DEFAULT 0,
    state_at TEXT NOT NULL DEFAULT '',
    state_id INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_at TEXT NOT NULL DEFAULT ''
  )`);
  db.run(`CREATE TABLE IF NOT EXISTS schedule_followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id TEXT NOT NULL,
    task_id INTEGER,
    title TEXT NOT NULL DEFAULT '',
    due_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    slot_id INTEGER,
    ahead_slot_id INTEGER,
    created_at TEXT NOT NULL
  )`);
  db.run("CREATE INDEX IF NOT EXISTS idx_schedule_followups_bot ON schedule_followups(bot_id, due_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_schedule_followups_slot ON schedule_followups(slot_id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_from ON messages(from_id, id)");
}

export function createScheduleFollowupModule(deps: ScheduleFollowupDeps) {
  const { db, settings } = deps;
  let running = false;
  /** Who was looked at last, so that a talkative bot never keeps the others waiting. */
  let lastBotId = "";
  let changed: Array<{ id: number; created: boolean }> = [];
  let timer: ReturnType<typeof setInterval> | null = null;

  function getCursor(botId: string): CursorRow {
    return db.query("SELECT * FROM schedule_followup_cursors WHERE bot_id = ?").get(botId) as CursorRow | null
      ?? { bot_id: botId, message_id: 0, state_at: "", state_id: 0, attempts: 0, next_at: "" };
  }

  function saveCursor(botId: string, patch: Partial<CursorRow>): void {
    const next = { ...getCursor(botId), ...patch };
    db.run(
      `INSERT INTO schedule_followup_cursors (bot_id, message_id, state_at, state_id, attempts, next_at) VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(bot_id) DO UPDATE SET message_id = excluded.message_id, state_at = excluded.state_at,
         state_id = excluded.state_id, attempts = excluded.attempts, next_at = excluded.next_at`,
      [botId, next.message_id, next.state_at, next.state_id, next.attempts, next.next_at],
    );
  }

  function getSlot(id: number): FollowupSlot | null {
    return db.query("SELECT * FROM bot_schedules WHERE id = ?").get(id) as FollowupSlot | null;
  }

  /**
   * The bot's next reports and ledger rows, oldest first, or null when it is not
   * time yet. A backlog is read in several looks, so nothing is passed over.
   */
  function collect(bot: { id: string; name: string }, nowMs: number): Look | null {
    const cursor = getCursor(bot.id);
    if (cursor.next_at > iso(nowMs)) return null;
    const floor = iso(nowMs - LOOKBACK_MS);
    const readers = [deps.hubBotId, "dashboard", ...deps.humanIds()];
    const reports = db.query(
      `SELECT id, text, sent_at FROM messages
        WHERE from_id = ? AND id > ? AND sent_at >= ? AND COALESCE(from_kind, '') != 'system'
          AND to_id IN (${readers.map(() => "?").join(", ")})
        ORDER BY id ASC LIMIT ?`,
    ).all(bot.id, cursor.message_id, floor, ...readers, cursor.attempts ? RETRY_REPORTS : MAX_REPORTS) as Array<{ id: number; text: string; sent_at: string }>;
    const ledger = db.query(
      `SELECT id, topic, status, summary, next_action, updated_at FROM shared_states
        WHERE bot_id = ?1 AND (updated_at > ?2 OR (updated_at = ?2 AND id > ?3)) AND updated_at >= ?4
          AND superseded_by IS NULL AND poison_flagged = 0
        ORDER BY updated_at ASC, id ASC LIMIT ?5`,
    ).all(bot.id, cursor.state_at, cursor.state_id, floor, cursor.attempts ? RETRY_LEDGER : MAX_LEDGER) as
      Array<{ id: number; topic: string; status: string; summary: string; next_action: string; updated_at: string }>;
    const times = [...reports.map((row) => row.sent_at), ...ledger.map((row) => row.updated_at)].sort();
    if (!times.length) return null;
    // Let HubBot finish reading the report first, but never wait for a bot that keeps talking.
    if (times.at(-1)! > iso(nowMs - settings.settleMs) && times[0]! > iso(nowMs - 4 * settings.settleMs)) return null;

    const zone = deps.timeZone();
    const text = (value: string | null | undefined, max: number) => deps.redact(clip(value ?? "", max));
    const reportRows = reports.map((row) => ({
      ref: `report-${row.id}`, at: localTime(row.sent_at, zone), text: deps.redact(ends(row.text, 1_500, 900)),
    }));
    const ledgerRows = ledger.map((row) => ({
      ref: `ledger-${row.id}`, at: localTime(row.updated_at, zone), topic: text(row.topic, 120), status: row.status,
      summary: text(row.summary, 600), next_action: text(row.next_action, 240),
    }));
    const open = db.query(
      `SELECT * FROM bot_schedules WHERE status IN ('pending', 'hold', 'deferred')
        ORDER BY (bot_id = ?) DESC, scheduled_at ASC LIMIT 40`,
    ).all(bot.id) as FollowupSlot[];
    const closed = db.query(
      "SELECT * FROM bot_schedules WHERE bot_id = ? AND status = 'done' AND updated_at >= ? ORDER BY updated_at DESC LIMIT 8",
    ).all(bot.id, floor) as FollowupSlot[];
    const repeating = db.query(
      "SELECT title, recurrence_kind, time_of_day FROM bot_schedule_series WHERE bot_id = ? AND active = 1 LIMIT 10",
    ).all(bot.id) as Array<{ title: string; recurrence_kind: string; time_of_day: string }>;
    const tasks = db.query(
      `SELECT id, title, description, latest_update, status, priority, due_at FROM tasks
        WHERE status IN ('queued', 'in_progress', 'review')
          AND EXISTS (SELECT 1 FROM json_each(tasks.assignees_json) a WHERE a.value = ?)
        ORDER BY CASE LOWER(COALESCE(priority, 'normal'))
                   WHEN 'urgent' THEN 0
                   WHEN 'high' THEN 1
                   WHEN 'normal' THEN 2
                   WHEN 'low' THEN 3
                   ELSE 2
                 END ASC,
                 updated_at DESC LIMIT 20`,
    ).all(bot.id) as Array<{ id: number; title: string; description: string; latest_update: string; status: string; priority: string; due_at: string | null }>;
    const asked = db.query(
      `SELECT bot_id, title, MAX(due_at) AS due_at FROM schedule_followups WHERE outcome = 'asked' AND due_at >= ?
        GROUP BY bot_id, title ORDER BY (bot_id = ?) DESC, MAX(id) DESC LIMIT 30`,
    ).all(iso(nowMs), bot.id) as Array<{ bot_id: string; title: string; due_at: string }>;
    const names = new Map(deps.listBots().map((item) => [item.id, item.name]));
    const who = (id: string) => (id === bot.id ? "이 봇" : (names.get(id) ?? "다른 봇"));
    const slotView = (slot: FollowupSlot) => ({
      slot_id: slot.id, at: localTime(slot.scheduled_at, zone), title: text(slot.title, 120), status: slot.status,
      task_id: slot.task_id, bot: who(slot.bot_id),
    });
    return {
      bot,
      cursor: {
        message_id: Math.max(cursor.message_id, ...reports.map((row) => row.id)),
        state_at: ledger.at(-1)?.updated_at ?? cursor.state_at,
        state_id: ledger.at(-1)?.id ?? cursor.state_id,
      },
      sources: [
        ...reportRows.map((row) => ({ ref: row.ref, text: row.text })),
        ...ledgerRows.map((row) => ({ ref: row.ref, text: `${row.topic}\n${row.summary}\n${row.next_action}` })),
      ],
      tasks: new Map(tasks.map((task) => [task.id, { title: task.title }])),
      slots: new Map([...open, ...closed].map((slot) => [slot.id, slot])),
      payload: {
        bot: bot.name,
        now: `${localTime(iso(nowMs), zone)} ${weekday(iso(nowMs), zone)}`,
        time_zone: `${zone} (UTC${utcOffset(nowMs, zone)})`,
        reports: reportRows,
        ledger: ledgerRows,
        open_slots: open.map(slotView),
        closed_slots: closed.map(slotView),
        asked: asked.map((row) => ({ title: text(row.title, 120), at: localTime(row.due_at, zone), bot: who(row.bot_id) })),
        repeating: repeating.map((row) => ({ title: text(row.title, 120), every: row.recurrence_kind, at: row.time_of_day })),
        tasks: tasks.map((task) => ({
          task_id: task.id, title: text(task.title, 140), about: text(task.description, 200), latest: text(task.latest_update, 200), status: task.status,
          priority: task.priority || "normal",
          due: task.due_at ? localTime(task.due_at, zone) : null,
        })),
      },
    };
  }

  /** Reads the answer. Anything not backed by the offered material is dropped. */
  function parseItems(look: Look, raw: unknown[], nowMs: number): Item[] {
    const zone = deps.timeZone();
    const out: Item[] = [];
    for (const entry of raw.slice(0, MAX_ITEMS)) {
      if (!entry || typeof entry !== "object") continue;
      const row = entry as Record<string, unknown>;
      const { action } = row;
      if (action !== "add" && action !== "ahead" && action !== "move" && action !== "over" && action !== "ask") continue;
      const line = (value: unknown, max: number) => deps.redact(clip(typeof value === "string" ? value : "", max));
      if (action === "ahead") {
        const slot = typeof row.slot_id === "number" ? look.slots.get(row.slot_id) : undefined;
        if (slot) {
          out.push({ action, kind: "deadline", title: slot.title, why: "", quote: "", dueMs: Date.parse(slot.scheduled_at), dayOnly: false, taskId: slot.task_id, slotId: slot.id });
        }
        continue;
      }
      const quote = flat(typeof row.quote === "string" ? row.quote : "");
      const source = look.sources.find((item) => item.ref === row.ref);
      if (!source || quote.length < 2 || !flat(source.text).includes(quote)) continue;
      const kind = row.kind === "deadline" ? "deadline" : "check";
      const slotId = typeof row.slot_id === "number" && look.slots.has(row.slot_id) ? row.slot_id : null;
      const taskId = typeof row.task_id === "number" && look.tasks.has(row.task_id) ? row.task_id : null;
      const title = line(row.title, 120);
      const why = line(row.why, 300);
      const when = WHEN.exec(typeof row.at === "string" ? row.at.trim() : "");
      // Local time was asked for. When the answer still names an offset, the offset counts.
      const at = !when ? null
        : when[3] ? `${when[1]}T${when[2]}:00${/^[+-]/.test(when[3]) ? when[3] : "Z"}`
        : deps.toUtc(when[1]!, when[2] ?? (kind === "deadline" ? DEADLINE_HOUR : CHECK_HOUR), zone);
      const dueMs = at ? Date.parse(at) : Number.NaN;
      if (action === "over") {
        if (slotId !== null) out.push({ action, kind, title, why, quote, dueMs, dayOnly: false, taskId, slotId });
        continue;
      }
      if (!title || !Number.isFinite(dueMs) || dueMs < nowMs + MIN_LEAD_MS || dueMs > nowMs + HORIZON_MS) continue;
      if (action === "move" && slotId === null) continue;
      out.push({ action, kind, title, why, quote, dueMs, dayOnly: !when![2], taskId, slotId });
    }
    return out;
  }

  /**
   * True when this step was handled before or already stands on the schedule.
   * One bot can have two things due at one moment, so another slot at that time
   * counts only when it is the same task or title, or when HubBot did not see it.
   */
  function known(look: Look, item: Item): boolean {
    const range = [look.bot.id, iso(item.dueMs - SAME_TIME_MS), iso(item.dueMs + SAME_TIME_MS)] as const;
    const slots = db.query("SELECT * FROM bot_schedules WHERE bot_id = ? AND scheduled_at BETWEEN ? AND ?")
      .all(...range) as FollowupSlot[];
    const same = (row: { task_id: number | null; title: string }) => row.task_id !== null && item.taskId !== null
      ? row.task_id === item.taskId
      : sameTitle(row.title, item.title);
    if (slots.some((slot) => same(slot) || (slot.status !== "done" && !look.slots.has(slot.id)))) return true;
    const handled = db.query("SELECT * FROM schedule_followups WHERE bot_id = ? AND due_at BETWEEN ? AND ?")
      .all(...range) as FollowupRow[];
    // Once the decision is made, a step that was only asked about may still go on the schedule.
    return handled.some((row) => same(row) && !(item.action === "add" && row.outcome === "asked" && row.slot_id === null));
  }

  function remember(botId: string, item: Item, outcome: string, slotId: number | null, aheadId: number | null, taskId = item.taskId): void {
    db.run(
      `INSERT INTO schedule_followups (bot_id, task_id, title, due_at, kind, outcome, slot_id, ahead_slot_id, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [botId, taskId, item.title, iso(item.dueMs), item.kind, outcome, slotId, aheadId, iso(Date.now())],
    );
  }

  function madeHere(slotId: number): FollowupRow | null {
    return db.query("SELECT * FROM schedule_followups WHERE slot_id = ? AND outcome IN ('added', 'moved') ORDER BY id DESC LIMIT 1")
      .get(slotId) as FollowupRow | null;
  }

  /** An open slot made here that still stands as it was made. Otherwise somebody else's word counts. */
  function ownSlot(slotId: number | null, dueAt: string): FollowupSlot | null {
    const slot = slotId === null ? null : getSlot(slotId);
    if (!slot || slot.source !== FOLLOWUP_SOURCE || slot.status === "done" || slot.scheduled_at !== dueAt) return null;
    return slot.updated_by === deps.hubBotId || slot.updated_by === slot.bot_id ? slot : null;
  }

  function create(look: Look, body: Record<string, unknown>): FollowupSlot {
    const slot = deps.createSlot(body);
    // The rest of this answer was given with this slot in mind.
    look.slots.set(slot.id, slot);
    changed.push({ id: slot.id, created: true });
    return slot;
  }

  function update(id: number, body: Record<string, unknown>): void {
    deps.updateSlot(id, body);
    changed.push({ id, created: false });
  }

  function closeEarly(slot: FollowupSlot | null, note: string): void {
    if (slot) update(slot.id, { status: "done", details: `${slot.details.slice(0, 1_200)}\n${note}` });
  }

  function dayAhead(dueMs: number): string {
    return iso(dueMs - DAY_MS);
  }

  function aheadTitle(item: Item): string {
    return labelled("마감 하루 전 점검", item.title, 140);
  }

  /** The check before a deadline, unless one of this work already stands in the last two days before it. */
  function addDayAhead(look: Look, item: Item, slot: FollowupSlot, nowMs: number): number | null {
    if (item.kind !== "deadline" || item.dueMs - DAY_MS < nowMs + MIN_LEAD_MS) return null;
    const near = db.query(
      `SELECT 1 FROM bot_schedules WHERE bot_id = ? AND task_id IS ? AND id != ? AND status != 'done'
          AND scheduled_at >= ? AND scheduled_at < ? LIMIT 1`,
    ).get(look.bot.id, slot.task_id, slot.id, iso(item.dueMs - 2 * DAY_MS), iso(item.dueMs));
    if (near) return null;
    return create(look, {
      bot_id: look.bot.id, theme: slot.theme, title: aheadTitle(item),
      why: `마감 ${localTime(iso(item.dueMs), deps.timeZone())}에 늦지 않게 준비 상태와 남은 일을 확인하기 위함`,
      details: "남은 일과 막힌 점을 보고해 주세요. 이미 끝났으면 done으로 바꿔 주세요.",
      scheduled_at: dayAhead(item.dueMs), duration_min: SLOT_MIN, task_id: slot.task_id,
    }).id;
  }

  function themeFor(look: Look, item: Item): string {
    const last = item.taskId === null ? null : db.query(
      "SELECT theme FROM bot_schedules WHERE task_id = ? ORDER BY id DESC LIMIT 1",
    ).get(item.taskId) as { theme: string } | null;
    return last?.theme || clip((item.taskId !== null && look.tasks.get(item.taskId)?.title) || item.title, 80);
  }

  function details(item: Item): string {
    return [
      `보고에 적힌 말: "${item.quote.length > 200 ? `${item.quote.slice(0, 199)}…` : item.quote}"`,
      item.kind === "deadline" ? "마감 시각입니다. 끝냈는지 결과를 보고해 주세요." : "",
      item.dayOnly ? `보고에 시각이 없어 ${item.kind === "deadline" ? DEADLINE_HOUR : CHECK_HOUR}으로 두었습니다.` : "",
    ].filter(Boolean).join("\n");
  }

  function ask(look: Look, item: Item): void {
    if (item.action !== "move" && known(look, item)) return;
    const when = localTime(iso(item.dueMs), deps.timeZone());
    deps.queueBriefing({
      botId: look.bot.id,
      title: clip(item.action === "move" ? `일정을 옮길지 확인: ${item.title}` : `일정에 올릴지 확인: ${item.title}`, 140),
      summary: item.action === "move"
        ? `${look.bot.name} 보고에 시각이 ${when}(으)로 적혀 있습니다. 지금 일정 #${item.slotId}은(는) 다른 시각입니다. ${item.why} 옮길지 대표님께 한 번 여쭙니다.`
        : `${look.bot.name}: ${when} ${item.title}. ${item.why} 일정에 올릴지 대표님께 한 번 여쭙니다.`,
      dedupKey: questionKey(look.bot.id, iso(item.dueMs), item.slotId, item.taskId),
      // Late is better than never: a date that passes before the next briefing is still asked once.
      expiresAt: item.dueMs + 2 * DAY_MS,
    });
    remember(look.bot.id, item, "asked", item.slotId, null);
  }

  /**
   * Takes back questions that settled themselves while they waited: the work was
   * closed, or somebody put the step on the schedule.
   */
  function dropSettledQuestions(nowMs: number): void {
    const rows = db.query("SELECT * FROM schedule_followups WHERE outcome = 'asked' AND due_at >= ?")
      .all(iso(nowMs - 2 * DAY_MS)) as FollowupRow[];
    for (const row of rows) {
      const dueMs = Date.parse(row.due_at);
      const task = row.task_id === null ? null
        : db.query("SELECT status, due_at FROM tasks WHERE id = ?").get(row.task_id) as { status: string; due_at: string | null } | null;
      const slot = row.slot_id === null ? null : getSlot(row.slot_id);
      // A step may hang on an earlier piece of work. That one being done says nothing
      // about the question, so only work due at the same time counts.
      const settled = (task?.status === "done" && task.due_at !== null && Math.abs(Date.parse(task.due_at) - dueMs) <= SAME_TIME_MS)
        || (row.slot_id !== null
          ? !slot || slot.status === "done" || Math.abs(Date.parse(slot.scheduled_at) - dueMs) <= SAME_TIME_MS
          : (db.query("SELECT * FROM bot_schedules WHERE bot_id = ? AND scheduled_at BETWEEN ? AND ?")
            .all(row.bot_id, iso(dueMs - SAME_TIME_MS), iso(dueMs + SAME_TIME_MS)) as FollowupSlot[])
            .some((item) => (row.task_id !== null && item.task_id === row.task_id) || sameTitle(item.title, row.title)));
      if (settled) deps.dropQuestion(questionKey(row.bot_id, row.due_at, row.slot_id, row.task_id));
    }
  }

  /** A decision that is still far off: the bot brings it up a week before the date. */
  function askLater(look: Look, item: Item): void {
    if (known(look, item)) return;
    const when = localTime(iso(item.dueMs), deps.timeZone());
    const question: Item = { ...item, title: labelled("대표님께 여쭙기", item.title, 120), dueMs: item.dueMs - ASK_AHEAD_MS };
    const slot = create(look, {
      bot_id: look.bot.id, theme: themeFor(look, item), title: question.title,
      why: item.why || `${when} 전에 대표님의 결정이 필요함`,
      details: `보고에 적힌 말: "${clip(item.quote, 200)}"\n${when} 전에 정해야 하는 일입니다. 지금 상황을 확인하고 대표님께 결정을 여쭤 주세요.`,
      scheduled_at: iso(question.dueMs), duration_min: SLOT_MIN,
      ...(item.taskId === null ? {} : { task_id: item.taskId }),
    });
    remember(look.bot.id, question, "added", slot.id, null, slot.task_id);
    remember(look.bot.id, item, "asked", null, null, slot.task_id);
  }

  function addedToday(botId: string, nowMs: number): number {
    return Number((db.query(
      "SELECT COUNT(*) AS n FROM schedule_followups WHERE bot_id = ? AND outcome = 'added' AND created_at >= ?",
    ).get(botId, iso(nowMs - DAY_MS)) as { n: number }).n);
  }

  function apply(look: Look, item: Item, nowMs: number): void {
    if (item.action === "over") {
      if (item.slotId === null) return;
      const made = madeHere(item.slotId);
      const checkOnly = made ? null : db.query("SELECT * FROM schedule_followups WHERE ahead_slot_id = ? ORDER BY id DESC LIMIT 1")
        .get(item.slotId) as FollowupRow | null;
      const row = made ?? checkOnly;
      if (!row) return;
      closeEarly(ownSlot(row.ahead_slot_id, dayAhead(Date.parse(row.due_at))), `먼저 끝났다는 보고로 닫음: "${clip(item.quote, 200)}"`);
      if (made) closeEarly(ownSlot(row.slot_id, row.due_at), `먼저 끝났다는 보고로 닫음: "${clip(item.quote, 200)}"`);
      return;
    }
    if (item.action === "ahead") {
      // A deadline that stood here before: it stays as it is and gets its check.
      const slot = getSlot(item.slotId!);
      if (!slot || slot.bot_id !== look.bot.id || slot.status !== "pending" || addedToday(look.bot.id, nowMs) >= MAX_ADDS_PER_DAY) return;
      // Changed while HubBot was reading: the next look sees it as it is now.
      const seen = look.slots.get(slot.id);
      if (!seen || seen.scheduled_at !== slot.scheduled_at || seen.title !== slot.title || seen.task_id !== slot.task_id) return;
      // It had its check already. If that one is gone, somebody took it away.
      if (db.query("SELECT 1 FROM schedule_followups WHERE slot_id = ? AND due_at = ? AND ahead_slot_id IS NOT NULL LIMIT 1").get(slot.id, slot.scheduled_at)) return;
      const check: Item = { ...item, kind: "check", title: aheadTitle(item), dueMs: item.dueMs - DAY_MS };
      if (known(look, check)) return;
      const checkId = addDayAhead(look, item, slot, nowMs);
      if (checkId !== null) remember(look.bot.id, check, "added", checkId, null, slot.task_id);
      return;
    }
    if (item.action === "ask") {
      const later = item.dueMs - nowMs > ASK_NOW_MS && addedToday(look.bot.id, nowMs) < MAX_ADDS_PER_DAY;
      (later ? askLater : ask)(look, item);
      return;
    }
    if (item.action === "move") {
      const slot = item.slotId === null ? null : getSlot(item.slotId);
      if (!slot || slot.bot_id !== look.bot.id || slot.status === "done") return;
      if (Math.abs(Date.parse(slot.scheduled_at) - item.dueMs) <= SAME_TIME_MS) return;
      const made = madeHere(slot.id);
      const before = db.query("SELECT outcome FROM schedule_followups WHERE slot_id = ? AND due_at = ? ORDER BY (outcome = 'asked') DESC LIMIT 1")
        .get(slot.id, iso(item.dueMs)) as { outcome: string } | null;
      if (before?.outcome === "asked") return;
      // Back to a time it already had is as likely an old note as a real change.
      if (before || !made || !ownSlot(slot.id, made.due_at)) {
        ask(look, item);
        return;
      }
      const kind = made.kind === "deadline" ? "deadline" : "check";
      const moved: Item = { ...item, kind, taskId: slot.task_id };
      update(slot.id, { scheduled_at: iso(item.dueMs), status: "pending", re_arm: true, details: details(moved) });
      const ahead = ownSlot(made.ahead_slot_id, dayAhead(Date.parse(made.due_at)));
      const inTime = item.dueMs - DAY_MS >= nowMs + MIN_LEAD_MS;
      if (ahead && inTime) {
        update(ahead.id, {
          scheduled_at: dayAhead(item.dueMs), status: "pending", re_arm: true,
          why: `마감 ${localTime(iso(item.dueMs), deps.timeZone())}에 늦지 않게 준비 상태와 남은 일을 확인하기 위함`,
        });
      } else {
        closeEarly(ahead, "마감이 하루 안으로 당겨져 닫음");
      }
      remember(look.bot.id, moved, "moved", slot.id, ahead && inTime ? ahead.id : null);
      return;
    }
    if (known(look, item)) return;
    if (addedToday(look.bot.id, nowMs) >= MAX_ADDS_PER_DAY) {
      ask(look, item);
      return;
    }
    const slot = create(look, {
      bot_id: look.bot.id, theme: themeFor(look, item), title: item.title,
      why: item.why || `${look.bot.name}의 보고에 적힌 ${item.kind === "deadline" ? "마감" : "다음 점검"}`,
      details: details(item), scheduled_at: iso(item.dueMs), duration_min: SLOT_MIN,
      ...(item.taskId === null ? {} : { task_id: item.taskId }),
    });
    const aheadId = addDayAhead(look, item, slot, nowMs);
    remember(look.bot.id, item, "added", slot.id, aheadId, slot.task_id);
  }

  /**
   * An open slot made here for the same step: same moment and the same task, or
   * the same title when no task is named. HubBot may register it a second time later, worded differently.
   */
  function findSameStep(botId: string, scheduledAt: string, taskId: number | null, title: string): number | null {
    const rows = db.query(
      `SELECT id, task_id, title FROM bot_schedules WHERE bot_id = ? AND scheduled_at = ? AND source = ? AND status != 'done'
          ORDER BY id ASC`,
    ).all(botId, scheduledAt, FOLLOWUP_SOURCE) as Array<{ id: number; task_id: number | null; title: string }>;
    return rows.find((row) => (taskId === null ? sameTitle(row.title, title) : row.task_id === taskId))?.id ?? null;
  }

  /** One look at one bot. Safe to call at any time; overlapping calls return at once. */
  async function sweep(): Promise<{ checked: number }> {
    if (running || settings.intervalMs <= 0 || !deps.isReady()) return { checked: 0 };
    running = true;
    try {
      dropSettledQuestions(Date.now());
      const bots = deps.listBots();
      const from = bots.findIndex((bot) => bot.id === lastBotId) + 1;
      for (const bot of [...bots.slice(from), ...bots.slice(0, from)]) {
        const look = collect(bot, Date.now());
        if (!look) continue;
        lastBotId = bot.id;
        const raw = await deps.askHubBot(look.payload).catch(() => null);
        if (raw === null) {
          const attempts = getCursor(bot.id).attempts + 1;
          saveCursor(bot.id, attempts < MAX_ATTEMPTS
            ? { attempts, next_at: iso(Date.now() + Math.min(RETRY_BASE_MS * 2 ** (attempts - 1), RETRY_MAX_MS)) }
            : { ...look.cursor, attempts: 0, next_at: "" });
          return { checked: 1 };
        }
        const now = Date.now();
        changed = [];
        db.transaction(() => {
          for (const item of parseItems(look, raw, now)) {
            const before = { changed: [...changed], slots: new Map(look.slots) };
            try {
              // A slot that cannot be written must not undo the others.
              db.transaction(() => apply(look, item, now))();
            } catch (error) {
              changed = before.changed;
              look.slots = before.slots;
              console.warn(`[schedule-followups] ${error instanceof Error ? error.message : String(error)}`);
            }
          }
          saveCursor(bot.id, { ...look.cursor, attempts: 0, next_at: "" });
        })();
        if (changed.length) deps.onSlotsChanged(changed);
        return { checked: 1 };
      }
      return { checked: 0 };
    } finally {
      running = false;
    }
  }

  function start(): void {
    if (timer || settings.intervalMs <= 0) return;
    timer = setInterval(() => {
      void sweep().catch((error) => console.warn(`[schedule-followups] ${error instanceof Error ? error.message : String(error)}`));
    }, settings.intervalMs);
    timer.unref?.();
  }

  function stop(): void {
    if (timer) clearInterval(timer);
    timer = null;
  }

  return { findSameStep, sweep, start, stop };
}
