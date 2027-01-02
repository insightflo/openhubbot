// Carry on: gets open work moving again that nothing else would touch.
//
// The wake-up calls a bot when a slot comes up. The status check asks whether
// work is left. The organization review thinks about why something is stuck.
// Between them open work could stand still without anybody saying "go on": a task
// whose bot answered but booked no next step, a step put off to a time that has
// passed, a slot whose wake-ups are used up.
//
// Twice an hour this module looks over every open task by plain code, without an
// LLM call, and tells the bot that owns a stopped one to carry on. What has a
// next date, waits for a person, is on hold on purpose or is looked after by
// another part is left alone.
//
//   - One message per bot and round, for a few tasks at a time.
//   - An hour between two messages about the same task, and three at most. Then
//     the organization review reads it, and a person hears of it once: at once
//     when the bot said nothing at all, in the daily briefing otherwise.
//   - The answer goes to HubBot like any report. What it says about a task also
//     goes on that task's log. A "nothing left" is judged by the status check:
//     nothing is closed here.
//   - Nobody can be told about work whose bot is gone. The organization review
//     takes it: it finds who can go on, hands the work over or asks a person. What
//     it has not settled a day later is one line of the daily briefing.
//
// Runtime dependencies are injected, so this module never imports the broker.

import type { Database } from "bun:sqlite";

export const CARRY_ON_MESSAGE_PREFIX = "[이어서 진행]";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

const MAX_TRIES = 3;
const MAX_TASKS_PER_MESSAGE = 3;
const MAX_BOTS_PER_ROUND = 8;
/** What was passed on is taken up again after this long, so that nothing is forgotten for good. */
const PASSED_MS = DAY_MS;
/** The wake-up looks this far back. An older slot is nobody's any more. */
const WAKE_REACH_MS = DAY_MS;
/** Work without a bot to tell: a day of standing still, a day for the review, then one line for all of it, each task once a week. */
const ABSENT_IDLE_MS = DAY_MS;
const ABSENT_GAP_MS = 20 * HOUR_MS;
const ABSENT_AGAIN_MS = 7 * DAY_MS;
const ABSENT_SHOWN = 6;
const ANSWER_SETTLE_MS = 2 * MINUTE_MS;
const LOG_MAX = 220;

const WITHIN_LIMITS = "이미 맡았거나 승인된 범위 안에서만 진행해 주세요. 돈, 삭제, 외부 발송·발행, 배포, 비밀값이 필요하면 하지 말고 무엇이 필요한지 알려 주세요.";

/** What a connector sends by itself when its bot could not answer. */
const FAILED_TURN = /^⚠️ \[[^\]\n]+\] 처리 중 오류/u;
/** The words the message asks for, and what bots make of them. */
const NOTHING_LEFT = /남은\s*(할\s*)?(일|작업|단계|것)\s*(이|은|은\s*더|이\s*더)?\s*(없|0\s*건)/u;

export interface CarryOnBot {
  id: string;
  name: string;
  online: boolean;
  muted: boolean;
  /** In the middle of a turn right now. */
  working: boolean;
}

export interface CarryOnDeps {
  db: Database;
  /** True only while HubBot has a usable LLM: without one nobody would read the answers. */
  isReady: () => boolean;
  listBots: () => CarryOnBot[];
  isHuman: (id: string) => boolean;
  timeZone: () => string;
  redact: (text: string) => string;
  /** Sends as HubBot under a key of its own and returns the message id, or null when it did not go out. */
  sendToBot: (botId: string, text: string, key: string) => number | null;
  /** The message that went out under this key, if one did. */
  sentAs: (key: string) => number | null;
  /** Puts what the owner said on the task's log. */
  noteAnswer: (taskId: number, botId: string, text: string, at: string) => void;
  /** The owner says nothing is left: somebody who can judge looks at it. */
  checkFinished: (taskId: number) => void;
  /** The organization review reads the task next, and not hours from now. True once it stands on its list with that date. */
  passOn: (taskId: number) => boolean;
  /** Posts or clears one incident line. For a bot that says nothing at all. False when alerts are off. */
  setIncident: (target: string, detail: string, open: boolean) => boolean;
  queueBriefing: (item: { taskId?: number; botId?: string; title: string; summary: string; key: string }) => void;
  hubBotId: string;
  settings: { tickMs: number; gapMs: number; idleMs: number; againMs: number };
}

/** Why an open task is left alone, or that it has stopped. */
export type Standing = "scheduled" | "held" | "person" | "looked_after" | "no_bot" | "away" | "muted" | "busy" | "recent" | "stopped";

interface TaskRow { id: number; title: string; status: string; priority: string | null; assignees_json: string; updates_json: string; room_id: string | null; created_at: string; due_at: string | null }
interface SlotRow { id: number; task_id: number; bot_id: string; title: string; scheduled_at: string; status: string; last_wakeup_skip_reason: string | null; updated_at: string; updated_by: string | null }
interface AskRow { task_id: number; bot_id: string; tries: number; first_asked_at: string; asked_at: string; message_id: number; seen_id: number; answered: number; told_at: string; passed_at: string; incident: string; send_key: string; stale: number }

type Stopped = { task: TaskRow; bot: CarryOnBot; why: string; lastWord: string; ask: AskRow | null };
/** Stopped work whose bot is not there to be told. */
type Absent = { task: TaskRow; who: string };
type Look = { standing: Standing; stopped?: Stopped; absent?: Absent };

const iso = (ms: number): string => new Date(ms).toISOString();

function clip(text: string, max: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length <= max ? line : `${line.slice(0, max - 1)}…`;
}

function parseList(raw: string | null | undefined): unknown[] {
  try {
    const parsed = JSON.parse(raw || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

const mentions = (line: string, id: number): boolean => new RegExp(`#${id}(?!\\d)`).test(line);

/**
 * The lines of an answer that are about one of several tasks: from the line that
 * names it to the line that names another one. Empty when it is not named.
 */
export function partAbout(text: string, id: number, others: number[]): string {
  if (!others.length) return text;
  const out: string[] = [];
  let mine = false;
  for (const line of text.split("\n")) {
    if (mentions(line, id)) mine = true;
    else if (others.some((other) => mentions(line, other))) mine = false;
    if (mine) out.push(line);
  }
  return out.join("\n");
}

export function saysNothingLeft(text: string): boolean {
  return NOTHING_LEFT.test(text);
}

export function ensureCarryOnSchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS carry_on_asks (
    task_id INTEGER PRIMARY KEY,
    bot_id TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    first_asked_at TEXT NOT NULL DEFAULT '',
    asked_at TEXT NOT NULL DEFAULT '',
    message_id INTEGER NOT NULL DEFAULT 0,
    seen_id INTEGER NOT NULL DEFAULT 0,
    answered INTEGER NOT NULL DEFAULT 0,
    told_at TEXT NOT NULL DEFAULT '',
    passed_at TEXT NOT NULL DEFAULT '',
    incident TEXT NOT NULL DEFAULT '',
    send_key TEXT NOT NULL DEFAULT '',
    stale INTEGER NOT NULL DEFAULT 0
  )`);
  // Work that changed hands, or was closed or opened again, is another piece of
  // work even when it looks the same at the next round. What was asked before is void.
  db.run(`CREATE TRIGGER IF NOT EXISTS carry_on_asks_stale AFTER UPDATE OF status, assignees_json ON tasks
    WHEN OLD.assignees_json IS NOT NEW.assignees_json OR (OLD.status IN ('queued', 'in_progress')) IS NOT (NEW.status IN ('queued', 'in_progress'))
    BEGIN UPDATE carry_on_asks SET stale = 1 WHERE task_id = NEW.id; END`);
  db.run("CREATE TABLE IF NOT EXISTS carry_on_absent (task_id INTEGER PRIMARY KEY, seen_at TEXT NOT NULL, passed_at TEXT NOT NULL DEFAULT '', told_at TEXT NOT NULL DEFAULT '')");
  db.run(`CREATE TABLE IF NOT EXISTS carry_on_rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    open INTEGER NOT NULL,
    stopped INTEGER NOT NULL,
    asked INTEGER NOT NULL,
    passed INTEGER NOT NULL,
    left_json TEXT NOT NULL DEFAULT '{}'
  )`);
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_from ON messages(from_id, id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(room_id, id)");
}

export function createCarryOnModule(deps: CarryOnDeps) {
  const { db, settings } = deps;
  let timer: ReturnType<typeof setInterval> | null = null;

  const text = (value: string | null | undefined, max: number): string => clip(deps.redact(value ?? ""), max);

  function localTime(at: string): string {
    const ms = Date.parse(at);
    if (!Number.isFinite(ms)) return at;
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: deps.timeZone(), month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(ms));
    const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
    return `${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
  }

  const askOf = (taskId: number) => db.query("SELECT * FROM carry_on_asks WHERE task_id = ?").get(taskId) as AskRow | null;
  const taskIds = (sql: string, ...params: string[]) => new Set((db.query(sql).all(...params) as Array<{ id: number | string | null }>).map((row) => Number(row.id)));

  /** What the whole hub says about its open work. Read once per round. */
  function surroundings(nowMs: number) {
    const now = iso(nowMs);
    const slots = new Map<number, SlotRow[]>();
    for (const slot of db.query("SELECT * FROM bot_schedules WHERE task_id IS NOT NULL AND status != 'done' ORDER BY scheduled_at").all() as SlotRow[]) {
      const list = slots.get(slot.task_id);
      if (list) list.push(slot);
      else slots.set(slot.task_id, [slot]);
    }
    return {
      slots,
      series: taskIds("SELECT DISTINCT task_id AS id FROM bot_schedule_series WHERE active = 1 AND task_id IS NOT NULL"),
      person: new Set([
        ...taskIds("SELECT SUBSTR(source_room_id, 6) AS id FROM human_approvals WHERE status = 'pending' AND source_room_id LIKE 'task:%'"),
        ...taskIds("SELECT task_id AS id FROM person_questions WHERE state IN ('new', 'open') AND task_id IS NOT NULL"),
        ...taskIds("SELECT task_id AS id FROM shared_states WHERE needs_ceo_decision = 1 AND superseded_by IS NULL AND poison_flagged = 0 AND task_id IS NOT NULL"),
        ...taskIds("SELECT SUBSTR(key, 6) AS id FROM org_review_cases WHERE key LIKE 'task:%' AND state = 'person'"),
      ]),
      lookedAfter: new Set([
        ...taskIds("SELECT task_id AS id FROM task_status_checks WHERE state = 'due' OR (state = 'waiting' AND deadline_at > ?)", now),
        // The review asked its owner already, or corrected something and watches it.
        ...taskIds("SELECT SUBSTR(key, 6) AS id FROM org_review_cases WHERE key LIKE 'task:%' AND state = 'problem' AND asked_at > ?", iso(nowMs - DAY_MS)),
        ...taskIds("SELECT task_id AS id FROM org_corrections WHERE state = 'watching' AND act != 'close_task'"),
      ]),
      bots: new Map(deps.listBots().map((bot) => [bot.id, bot])),
    };
  }

  const byPerson = (slot: SlotRow): boolean => slot.updated_by === "dashboard" || (Boolean(slot.updated_by) && deps.isHuman(slot.updated_by!));

  /** A slot that still brings its task forward by itself. */
  function carries(slot: SlotRow, nowMs: number): "scheduled" | "held" | null {
    const now = iso(nowMs);
    const dayAgo = iso(nowMs - WAKE_REACH_MS);
    if (slot.status === "hold") {
      // Parked because its bot went away: the hub takes it up again itself.
      if (slot.last_wakeup_skip_reason === "bot_offline_auto_hold" || byPerson(slot)) return "held";
      // Put aside for a reason. A day after its time the reason is worth a question.
      return slot.scheduled_at > dayAgo || slot.updated_at > dayAgo ? "held" : null;
    }
    if (slot.scheduled_at > now) return "scheduled";
    // Due right now: the wake-up is on it until it has used up its tries.
    if (slot.status === "pending") return slot.scheduled_at > dayAgo && slot.last_wakeup_skip_reason !== "max_wakeups_reached" ? "scheduled" : null;
    // Put off without a new time.
    return slot.updated_at > dayAgo ? "held" : null;
  }

  /** When these bots last said something about this very task. Notes of the hub and errors of a connector are no words. */
  function wordsAt(task: TaskRow, by: (id: string) => boolean, owners: string[], ask: AskRow | null): string {
    const times = [""];
    for (const entry of parseList(task.updates_json) as Array<{ at?: string; by?: string }>) {
      if (entry.at && entry.by && by(entry.by)) times.push(entry.at);
    }
    for (const row of db.query("SELECT from_id, text, sent_at FROM messages WHERE room_id = ? AND COALESCE(from_kind, '') != 'system' ORDER BY id DESC LIMIT 40").all(`task:${task.id}`) as Array<{ from_id: string; text: string; sent_at: string }>) {
      if (by(row.from_id) && !FAILED_TURN.test(row.text ?? "")) times.push(row.sent_at);
    }
    for (const id of owners) {
      const noted = (db.query("SELECT MAX(updated_at) AS at FROM shared_states WHERE task_id = ? AND bot_id = ?").get(task.id, id) as { at: string | null }).at;
      if (noted) times.push(noted);
    }
    if (ask && ask.message_id && owners.includes(ask.bot_id)) {
      for (const row of db.query("SELECT text, sent_at FROM messages WHERE from_id = ? AND reply_to_id = ?").all(ask.bot_id, ask.message_id) as Array<{ text: string; sent_at: string }>) {
        if (!FAILED_TURN.test(row.text ?? "")) times.push(row.sent_at);
      }
    }
    return times.sort().at(-1)!;
  }

  /** When somebody who works on it last said something about this task. */
  function lastWordAt(task: TaskRow, owners: string[], ask: AskRow | null): string {
    const said = wordsAt(task, (id) => id !== deps.hubBotId && id !== "schedule-sync", owners, ask);
    return said > task.created_at ? said : task.created_at;
  }

  function look(task: TaskRow, around: ReturnType<typeof surroundings>, nowMs: number): Look {
    const open = around.slots.get(task.id) ?? [];
    const carried = open.map((slot) => carries(slot, nowMs));
    if (around.series.has(task.id) || carried.includes("scheduled")) return { standing: "scheduled" };
    if (around.person.has(task.id)) return { standing: "person" };
    const owners = parseList(task.assignees_json).map(String).filter((id) => id && id !== deps.hubBotId);
    const workers = owners.map((id) => around.bots.get(id)).filter((bot): bot is CarryOnBot => bot !== undefined);
    // Parked only because its bot is gone: that is work nobody does, not a hold with a reason.
    const parked = workers.length > 0 && workers.every((bot) => !bot.online)
      && open.every((slot, index) => carried[index] !== "held" || slot.last_wakeup_skip_reason === "bot_offline_auto_hold");
    if (carried.includes("held") && !parked) return { standing: "held" };
    if (around.lookedAfter.has(task.id)) return { standing: "looked_after" };
    if (!workers.length && owners.some(deps.isHuman)) return { standing: "person" };
    const there = workers.filter((bot) => bot.online && !bot.muted);
    if (!there.length && workers.some((bot) => bot.muted)) return { standing: "muted" };
    if (there.some((bot) => bot.working)) return { standing: "busy" };
    const ask = askOf(task.id);
    const lastWord = lastWordAt(task, owners, ask);
    if (!there.length) {
      const long = Date.parse(lastWord) <= nowMs - ABSENT_IDLE_MS;
      const who = workers.length ? `${workers.map((bot) => bot.name).join(", ")} 끊김` : "맡은 봇 없음";
      return { standing: workers.length ? "away" : "no_bot", ...(long ? { absent: { task, who } } : {}) };
    }
    if (Date.parse(lastWord) > nowMs - settings.idleMs) return { standing: "recent" };
    const late = open.at(-1);
    const bot = there.find((one) => one.id === late?.bot_id) ?? there[0]!;
    const why = !late ? "다음 일정이 없음"
      : late.status === "pending" ? `일정 “${text(late.title, 50)}”(${localTime(late.scheduled_at)})이 때가 지났는데 그대로임`
      : late.status === "hold" ? `보류한 일정 “${text(late.title, 50)}”의 때(${localTime(late.scheduled_at)})가 지남`
      : `미룬 일정 “${text(late.title, 50)}”의 때(${localTime(late.scheduled_at)})가 지남`;
    return { standing: "stopped", stopped: { task, bot, why, lastWord, ask } };
  }

  /** HubBot asked this bot something a short while ago and it has not said anything since. */
  function stillAsked(botId: string, nowMs: number): boolean {
    const asked = db.query("SELECT MAX(id) AS id FROM messages WHERE from_id = ? AND to_id = ? AND sent_at > ?").get(deps.hubBotId, botId, iso(nowMs - settings.againMs)) as { id: number | null };
    if (!asked.id) return false;
    return db.query("SELECT 1 FROM messages WHERE from_id = ? AND id > ? AND COALESCE(from_kind, '') != 'system' LIMIT 1").get(botId, asked.id) === null;
  }

  function messageFor(items: Stopped[]): string {
    const tasks = items.map(({ task, why, lastWord }) => [
      `• 업무 #${task.id} “${text(task.title, 90)}”`,
      `  ${why}. 마지막 소식: ${localTime(lastWord)}.${task.due_at ? ` 기한: ${localTime(task.due_at)}.` : ""}`,
    ].join("\n"));
    return [
      `${CARRY_ON_MESSAGE_PREFIX} 맡으신 업무 ${items.length}건이 멈춰 있습니다. 지금 이어서 해 주세요.`,
      ...tasks,
      "",
      "이 메시지에 답글 하나로, 업무 번호마다 한 줄씩 적어 주세요.",
      "- 이어서 할 수 있으면: 지금 하고, 한 일과 다음 단계·날짜",
      "- 이미 끝났으면: “남은 일 없음”과 확인할 수 있는 근거. 완료 기준에 맞는지는 허브봇이 확인합니다.",
      "- 대표님만 정하실 수 있으면: 무엇을 언제까지 정하셔야 하는지",
      `(${WITHIN_LIMITS})`,
    ].join("\n");
  }

  /**
   * The hub may stop between writing down and sending. What went out under the
   * key gets its number. What did not was never asked, and is not counted.
   */
  function bindSent(): void {
    for (const ask of db.query("SELECT * FROM carry_on_asks WHERE message_id = 0 AND send_key != ''").all() as AskRow[]) {
      const sent = deps.sentAs(ask.send_key);
      if (sent !== null) db.run("UPDATE carry_on_asks SET message_id = ?1, seen_id = ?1 WHERE task_id = ?2", [sent, ask.task_id]);
      else if (ask.tries <= 1 && !ask.incident) db.run("DELETE FROM carry_on_asks WHERE task_id = ?", [ask.task_id]);
      else db.run("UPDATE carry_on_asks SET tries = MAX(tries - 1, 0), asked_at = '', send_key = '' WHERE task_id = ?", [ask.task_id]);
    }
  }

  /** Still open, still this bot's, and so all the time since it was asked. An answer that comes later than that says nothing any more. */
  function stillTheirs(ask: AskRow): boolean {
    if (ask.stale) return false;
    const task = db.query("SELECT status, assignees_json FROM tasks WHERE id = ?").get(ask.task_id) as { status: string; assignees_json: string } | null;
    return task !== null && (task.status === "queued" || task.status === "in_progress") && parseList(task.assignees_json).map(String).includes(ask.bot_id);
  }

  /**
   * Puts what came back on the task it is about. Only a reply to the message that
   * asked last is an answer to it. A message to HubBot that merely names the task
   * shows that the bot is there, but is no news for the log.
   *
   * `answered` says that the bot is not silent, nothing more. Whether the work
   * moves is read from the task itself, each round anew.
   */
  function readAnswers(nowMs: number): void {
    const asks = db.query("SELECT * FROM carry_on_asks WHERE message_id > 0").all() as AskRow[];
    for (const ask of asks) {
      if (!stillTheirs(ask)) continue;
      const rows = db.query(
        `SELECT id, text, sent_at, reply_to_id FROM messages
          WHERE from_id = ? AND id > ? AND (reply_to_id = ? OR to_id = ?) AND sent_at <= ? AND COALESCE(from_kind, '') != 'system' ORDER BY id LIMIT 10`,
      ).all(ask.bot_id, Math.max(ask.seen_id, ask.message_id), ask.message_id, deps.hubBotId, iso(nowMs - Math.min(ANSWER_SETTLE_MS, settings.gapMs))) as
        Array<{ id: number; text: string; sent_at: string; reply_to_id: number | null }>;
      const named = new RegExp(`업무\\s*#${ask.task_id}(?!\\d)`, "u");
      const others = asks.filter((other) => other.message_id === ask.message_id && other.task_id !== ask.task_id).map((other) => other.task_id);
      let answered = ask.answered;
      for (const row of rows) {
        const words = row.text ?? "";
        if (FAILED_TURN.test(words)) continue;
        if (row.reply_to_id !== ask.message_id) {
          if (named.test(words)) answered = 1;
          continue;
        }
        // An answer about one of several tasks says nothing about the others. One
        // that names none of them ("on it") comes from a bot that is there, and is no news about any.
        const about = partAbout(words, ask.task_id, others);
        if (about.trim() || !others.some((other) => mentions(words, other))) answered = 1;
        if (!about.trim()) continue;
        deps.noteAnswer(ask.task_id, ask.bot_id, text(about, LOG_MAX), row.sent_at);
        if (saysNothingLeft(about)) deps.checkFinished(ask.task_id);
      }
      const seen = rows.at(-1)?.id ?? ask.seen_id;
      if (answered !== ask.answered || seen !== ask.seen_id) db.run("UPDATE carry_on_asks SET answered = ?, seen_id = ? WHERE task_id = ?", [answered, seen, ask.task_id]);
    }
  }

  /** A person hears once that asking did not help: at once of a silent bot, in the daily briefing of the rest. */
  function tell({ task, bot, ask }: Stopped, nowMs: number): void {
    let incident = ask!.incident;
    if (!ask!.answered) {
      const target = `업무 #${task.id} 멈춤`;
      const back = (db.query("SELECT text FROM messages WHERE from_id = ? AND reply_to_id = ? ORDER BY id DESC LIMIT 1").get(bot.id, ask!.message_id) as { text: string } | null)?.text ?? "";
      const silence = FAILED_TURN.test(back) ? `오류만 돌아옵니다(${text(back, 120)})` : "답이 없습니다";
      const open = new Set((db.query("SELECT title FROM hub_open_incidents WHERE state = 'open'").all() as Array<{ title: string }>).map((row) => row.title));
      // The wake-up may have rung for the same silence already.
      const rung = (db.query("SELECT id FROM bot_schedules WHERE task_id = ? AND status != 'done'").all(task.id) as Array<{ id: number }>).some((slot) => open.has(`일정 #${slot.id} 멈춤`));
      if (open.has(target) || (!incident && !rung && deps.setIncident(target, `${bot.name}에게 ${ask!.tries}번 이어서 해 달라고 했지만 ${silence}: ${text(task.title, 80)}`, true))) incident = target;
    } else {
      const said = (parseList(task.updates_json) as Array<{ by?: string; text?: string }>).filter((entry) => entry.by === bot.id && entry.text).at(-1)?.text;
      deps.queueBriefing({
        taskId: task.id, botId: bot.id, key: `carry-on:${task.id}:${ask!.first_asked_at}`, title: `이어서 진행되지 않는 업무 #${task.id}`,
        summary: clip(`${text(task.title, 80)}: ${bot.name}에게 ${ask!.tries}번 이어서 해 달라고 했지만 다음 단계가 잡히지 않았습니다.${said ? ` 마지막 답: ${text(said, 110)}` : ""}`, 260),
      });
    }
    db.run("UPDATE carry_on_asks SET told_at = ?, incident = ? WHERE task_id = ?", [iso(nowMs), incident, task.id]);
  }

  /** Asked often enough: the review takes over. It counts once the review has it. Until then it is tried again each round. */
  function passOn(item: Stopped, nowMs: number): boolean {
    if (!item.ask!.told_at) tell(item, nowMs);
    if (!deps.passOn(item.task.id)) return false;
    db.run("UPDATE carry_on_asks SET passed_at = ? WHERE task_id = ?", [iso(nowMs), item.task.id]);
    return true;
  }

  /** The silent bot said something about this very task, or moved a slot of it itself. */
  function spoke(ask: AskRow, task: TaskRow): boolean {
    return ask.answered === 1 || wordsAt(task, (id) => id === ask.bot_id, [ask.bot_id], ask) > ask.asked_at
      || db.query("SELECT 1 FROM bot_schedules WHERE task_id = ? AND updated_by = ? AND updated_at > ?").get(ask.task_id, ask.bot_id, ask.asked_at) !== null;
  }

  /**
   * Work that moves again, waits for somebody or is over needs no count any more.
   * So does work that went to another bot: should it come back, it is asked anew,
   * and an old answer belongs to no message that still counts.
   *
   * An incident says that a bot is silent about a task. A new date or a hold that
   * others put on it does not change that, so it ends only when the bot speaks of
   * the task, or the task is over or no longer its own.
   */
  function settle(tasks: Map<number, TaskRow>, standings: Map<number, Standing>, nowMs: number): void {
    for (const ask of db.query("SELECT * FROM carry_on_asks").all() as AskRow[]) {
      const task = tasks.get(ask.task_id);
      const standing = standings.get(ask.task_id);
      const moved = task !== undefined && !stillTheirs(ask);
      const over = !task || moved || standing === "scheduled" || standing === "held" || standing === "person";
      if (over && ask.incident) {
        if (task && !moved && !spoke(ask, task)) continue;
        const how = !task ? "업무가 닫히거나 확인으로 넘어갔습니다." : moved ? "담당이 바뀌었거나 업무가 새로 열렸습니다." : "담당 봇이 이 업무에 다시 답했습니다.";
        // While alerts are off the line stays open, and is cleared once they are back.
        if (!deps.setIncident(ask.incident, how, false)) continue;
      }
      if (over) {
        db.run("DELETE FROM carry_on_asks WHERE task_id = ?", [ask.task_id]);
        continue;
      }
      if (ask.told_at === "" || Date.parse(ask.told_at) > nowMs - PASSED_MS) continue;
      if (!ask.incident) db.run("DELETE FROM carry_on_asks WHERE task_id = ?", [ask.task_id]);
      // The incident still stands. Only the count starts again.
      else db.run("UPDATE carry_on_asks SET tries = 0, told_at = '', passed_at = '', first_asked_at = '', answered = 0 WHERE task_id = ?", [ask.task_id]);
    }
  }

  /**
   * Work whose bot is gone goes to the organization review, which finds who can go
   * on, hands it over or asks a person ("person" and "looked_after" from then on).
   * Only what it left open a day later is told, with what it found.
   */
  function reportAbsent(absent: Absent[], standings: Map<number, Standing>, nowMs: number): void {
    const now = iso(nowMs);
    const known = new Map((db.query("SELECT * FROM carry_on_absent").all() as Array<{ task_id: number; seen_at: string; passed_at: string; told_at: string }>).map((row) => [row.task_id, row]));
    for (const id of known.keys()) {
      if (standings.get(id) !== "away" && standings.get(id) !== "no_bot") db.run("DELETE FROM carry_on_absent WHERE task_id = ?", [id]);
    }
    for (const { task } of absent) {
      if (!known.has(task.id)) db.run("INSERT INTO carry_on_absent (task_id, seen_at) VALUES (?, ?)", [task.id, now]);
      // Passed on counts once the review has it on its list. Until then it is tried again each round.
      if (!known.get(task.id)?.passed_at && deps.passOn(task.id)) db.run("UPDATE carry_on_absent SET passed_at = ? WHERE task_id = ?", [now, task.id]);
    }
    if ([...known.values()].some((row) => row.told_at > iso(nowMs - ABSENT_GAP_MS))) return;
    const left = absent.filter(({ task }) => {
      const row = known.get(task.id);
      return row !== undefined && row.seen_at <= iso(nowMs - ABSENT_GAP_MS) && row.told_at <= iso(nowMs - ABSENT_AGAIN_MS);
    });
    if (!left.length) return;
    const lines = left.slice(0, ABSENT_SHOWN).map(({ task, who }) => {
      const found = (db.query("SELECT summary FROM org_review_cases WHERE key = ? AND state IN ('problem', 'waiting')").get(`task:${task.id}`) as { summary: string } | null)?.summary;
      return `#${task.id} ${text(task.title, 30)}(${who}${found ? `, ${text(found, 50)}` : ""})`;
    });
    deps.queueBriefing({
      key: `carry-on-absent:${now}`, title: `이어서 맡을 봇을 찾지 못한 업무 ${left.length}건`,
      summary: `${lines.join(", ")}${left.length > ABSENT_SHOWN ? ` 외 ${left.length - ABSENT_SHOWN}건` : ""}. 봇을 다시 연결하거나 다른 봇에게 맡기면 이어집니다.`,
    });
    for (const { task } of left) db.run("UPDATE carry_on_absent SET told_at = ? WHERE task_id = ?", [now, task.id]);
  }

  function lastRoundAt(): number {
    const row = db.query("SELECT at FROM carry_on_rounds ORDER BY id DESC LIMIT 1").get() as { at: string } | null;
    return row ? Date.parse(row.at) : 0;
  }

  /** One round, when it is time for it. Everything here is plain code and quick. */
  function sweep(nowMs = Date.now()): { open: number; stopped: number; asked: number; passed: number } | null {
    if (settings.tickMs <= 0 || !deps.isReady() || nowMs - lastRoundAt() < settings.gapMs) return null;
    bindSent();
    readAnswers(nowMs);
    const around = surroundings(nowMs);
    const tasks = db.query("SELECT * FROM tasks WHERE status IN ('queued', 'in_progress') ORDER BY id").all() as TaskRow[];
    const standings = new Map<number, Standing>();
    const stopped: Stopped[] = [];
    const absent: Absent[] = [];
    for (const task of tasks) {
      const { standing, stopped: one, absent: gone } = look(task, around, nowMs);
      standings.set(task.id, standing);
      if (one) stopped.push(one);
      if (gone) absent.push(gone);
    }
    settle(new Map(tasks.map((task) => [task.id, task])), standings, nowMs);
    reportAbsent(absent, standings, nowMs);
    const perBot = new Map<string, Stopped[]>();
    let passed = 0;
    // What runs out first goes first, then what has stood still longest.
    for (const item of stopped.sort((a, b) => (a.task.due_at ?? "9").localeCompare(b.task.due_at ?? "9") || a.lastWord.localeCompare(b.lastWord))) {
      item.ask = askOf(item.task.id);
      if (item.ask?.passed_at || (item.ask && Date.parse(item.ask.asked_at) > nowMs - settings.againMs)) continue;
      if (item.ask && item.ask.tries >= MAX_TRIES) {
        if (passOn(item, nowMs)) passed += 1;
        continue;
      }
      const list = perBot.get(item.bot.id) ?? [];
      if (!perBot.has(item.bot.id) && (perBot.size >= MAX_BOTS_PER_ROUND || stillAsked(item.bot.id, nowMs))) continue;
      if (list.length < MAX_TASKS_PER_MESSAGE) perBot.set(item.bot.id, [...list, item]);
    }
    let asked = 0;
    const now = iso(nowMs);
    for (const [botId, items] of perBot) {
      // Written down first, all tasks of the message at once and under its key.
      // Should the hub stop in between, `bindSent` knows whether it went out.
      const key = `carry-on:${crypto.randomUUID()}`;
      db.transaction(() => {
        for (const { task } of items) {
          db.run(
            `INSERT INTO carry_on_asks (task_id, bot_id, tries, first_asked_at, asked_at, send_key) VALUES (?1, ?2, 1, ?3, ?3, ?4)
             ON CONFLICT(task_id) DO UPDATE SET bot_id = ?2, tries = tries + 1, first_asked_at = CASE WHEN first_asked_at = '' THEN ?3 ELSE first_asked_at END,
               asked_at = ?3, message_id = 0, seen_id = 0, send_key = ?4, stale = 0`,
            [task.id, botId, now, key],
          );
        }
      })();
      let messageId: number | null;
      try {
        messageId = deps.sendToBot(botId, messageFor(items), key);
      } catch (error) {
        // It may have gone out all the same, so the note stays and `bindSent` looks. The others get theirs.
        console.warn(`[carry-on] ${botId}: ${error instanceof Error ? error.message : String(error)}`);
        continue;
      }
      db.transaction(() => {
        for (const { task, ask } of items) {
          if (messageId !== null) db.run("UPDATE carry_on_asks SET message_id = ?1, seen_id = ?1 WHERE task_id = ?2", [messageId, task.id]);
          else if (!ask) db.run("DELETE FROM carry_on_asks WHERE task_id = ?", [task.id]);
          else db.run("UPDATE carry_on_asks SET bot_id = ?, tries = ?, first_asked_at = ?, asked_at = ?, message_id = ?, seen_id = ? WHERE task_id = ?",
            [ask.bot_id, ask.tries, ask.first_asked_at, ask.asked_at, ask.message_id, ask.seen_id, task.id]);
        }
      })();
      if (messageId !== null) asked += items.length;
    }
    const left: Record<string, number> = {};
    for (const standing of standings.values()) if (standing !== "stopped") left[standing] = (left[standing] ?? 0) + 1;
    db.run("INSERT INTO carry_on_rounds (at, open, stopped, asked, passed, left_json) VALUES (?, ?, ?, ?, ?, ?)", [now, tasks.length, stopped.length, asked, passed, JSON.stringify(left)]);
    db.run("DELETE FROM carry_on_rounds WHERE at < ?", [iso(nowMs - 30 * DAY_MS)]);
    return { open: tasks.length, stopped: stopped.length, asked, passed };
  }

  /** How the last round went, for HubBot's own audit and for people. */
  function report(): Record<string, unknown> {
    const last = db.query("SELECT * FROM carry_on_rounds ORDER BY id DESC LIMIT 1").get() as { at: string; open: number; stopped: number; asked: number; passed: number; left_json: string } | null;
    return {
      last_round: last ? { at: last.at, open: last.open, stopped: last.stopped, asked: last.asked, passed_on: last.passed, left_alone: JSON.parse(last.left_json) } : null,
      last_day: db.query("SELECT COUNT(*) AS rounds, COALESCE(SUM(asked), 0) AS asked, COALESCE(SUM(passed), 0) AS passed_on FROM carry_on_rounds WHERE at >= ?").get(iso(Date.now() - DAY_MS)),
      asked_now: (db.query("SELECT * FROM carry_on_asks ORDER BY asked_at DESC LIMIT 20").all() as AskRow[])
        .map((ask) => ({ task_id: ask.task_id, bot_id: ask.bot_id, tries: ask.tries, asked_at: ask.asked_at, answered: ask.answered === 1, passed_on_at: ask.passed_at || null })),
    };
  }

  function start(): void {
    if (timer || settings.tickMs <= 0) return;
    timer = setInterval(() => {
      try {
        sweep();
      } catch (error) {
        console.warn(`[carry-on] ${error instanceof Error ? error.message : String(error)}`);
      }
    }, settings.tickMs);
    timer.unref?.();
  }

  function stop(): void {
    if (timer) clearInterval(timer);
    timer = null;
  }

  return { sweep, start, stop, report };
}

export type CarryOn = ReturnType<typeof createCarryOnModule>;
