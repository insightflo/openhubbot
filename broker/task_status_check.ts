// Task status check: keeps a task's status true to the work behind it.
//
// Closing the last schedule of a task used to move it to `review`, even while
// its bot was still working. With an LLM connected the broker now leaves the
// task open and asks HubBot (Rust `/internal/task-status-check`, no tools)
// whether work is left. The same check looks again at tasks that already sit
// in `review` or `done` when their bot reports later.
//
// The model only answers. This module decides what an answer may change:
//   - it marks a task done only when it is a round of a routine HubBot itself
//     repeats, the bot reported it finished, and nothing in it needs a person
//     (`routineReport`). Every other finished task goes to `review`;
//   - it never reopens a task or a review that a person set, it leaves one
//     line for the daily briefing instead;
//   - it looks once per new report, and falls back to plain `review` when no
//     answer comes.
//
// When the reports do not settle it, HubBot asks a partner. It picks one from
// the bots that are online on this hub by what they do, never by a fixed name.
// The broker sends the question only to a bot on that list. When no bot fits,
// or two did not help, a person decides.
//
// Runtime dependencies are injected, so this module never imports the broker.

import type { Database } from "bun:sqlite";

export const TASK_STATUS_CHECK_BATCH = 5;
const DAY_MS = 24 * 60 * 60_000;
const DONE_LOOKBACK_MS = 3 * DAY_MS;
const REVIEW_COOLDOWN_MS = 30 * 60_000;
const DONE_COOLDOWN_MS = 3 * 60 * 60_000;
const RETRY_BASE_MS = 5 * 60_000;
const MAX_ATTEMPTS = 3;
const OPEN_COOLDOWN_MS = 30 * 60_000;
const OVERDUE_CHECKIN_MS = 2 * 60 * 60_000;
const MAX_PROACTIVE_FOLLOWUPS = 2;
const HIGH_PRIORITY_MIN_SETTLE_MS = 10_000;
const HIGH_PRIORITY_MIN_COOLDOWN_MS = 5 * 60_000;
const HIGH_PRIORITY_MIN_REPLY_WAIT_MS = 15 * 60_000;
const HIGH_PRIORITY_MIN_OVERDUE_MS = 15 * 60_000;
const REASON_MAX = 160;
const QUESTION_MAX = 400;
const MAX_PARTNERS_ASKED = 2;
const PARTNER_LIST_MAX = 40;
/** Other rounds that must exist before work counts as a routine. */
const ROUTINE_MIN_OTHER_ROUNDS = 2;
/** Shorter titles say too little to tell two routines apart. */
const ROUTINE_TITLE_MIN = 4;
const ROUTINE_LOOKBACK_MS = 60 * DAY_MS;

export function taskPriorityRank(priority: string | null | undefined): number {
  switch (String(priority ?? "").trim().toLowerCase()) {
    case "urgent": return 0;
    case "high": return 1;
    case "normal": return 2;
    case "low": return 3;
    default: return 2;
  }
}

export function isHighPriorityTask(priority: string | null | undefined): boolean {
  const norm = String(priority ?? "").trim().toLowerCase();
  return norm === "urgent" || norm === "high";
}

/**
 * Scales a base interval down by half for high/urgent tasks while enforcing a
 * production floor so check-ins never spam, yet preserving proportionality for
 * small test-configured intervals.
 */
export function priorityDurationMs(priority: string | null | undefined, baseMs: number, prodFloorMs: number): number {
  if (baseMs <= 0) return 0;
  if (!isHighPriorityTask(priority)) return baseMs;
  const half = Math.floor(baseMs / 2);
  return baseMs >= prodFloorMs ? Math.max(prodFloorMs, half) : Math.max(1, half);
}

export type TaskStatusVerdict = "working" | "finished" | "unclear";

export interface TaskStatusCheckTaskRow {
  id: number;
  title: string;
  description: string;
  status: string;
  priority?: string | null;
  due_at?: string | null;
  created_by?: string | null;
  assignees_json: string;
  updates_json?: string;
  room_id: string | null;
  latest_message_id: number | null;
  auto_created: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  revision?: number;
  version?: number;
  status_changed_at?: string | null;
  status_changed_by?: string | null;
}

/** A bot on this hub that could be asked. `hint` says what it does. */
export interface TaskStatusCheckPartner {
  id: string;
  name: string;
  hint: string;
}

type Asked = { bot_id: string; message_id: number; at: string; question: string };

type UpdateEntry = { at: string; by: string; kind: string; text: string };

interface CheckRow {
  task_id: number;
  /** `due`: schedules just ended or overdue adoption needs a look. `waiting`: answered, look again on a new report or bounded follow-up. */
  state: "due" | "waiting" | "idle";
  next_at: string;
  deadline_at: string | null;
  attempts: number;
  seen_at: string;
  asked_for: string;
  /** Partners asked since the last clear answer. Kept when a person decides, so a late answer still counts. */
  asked_json: string;
  /** Bounded count of automated proactive follow-ups since the last real report. */
  followup_count: number;
  last_followup_at: string;
  checked_at: string;
  /** Overdue anchor ISO timestamp already escalated once to CEO briefing. */
  escalated_for: string;
}

export interface TaskStatusCheckDeps {
  db: Database;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** True when a person let HubBot act without asking each time. */
  mayFinishRoutines: () => boolean;
  /** Returns the raw `results` array, or null when no answer came. */
  askHubBot: (tasks: Array<Record<string, unknown>>) => Promise<unknown[] | null>;
  parseUpdates: (raw: string | undefined | null) => UpdateEntry[];
  appendUpdate: (raw: string | undefined | null, entry: UpdateEntry & { kind: "status" | "reply" }) => string;
  peerLabel: (id: string) => string;
  redact: (text: string) => string;
  /** Online bots that may be asked, best known first. Read fresh on every look. */
  listPartners: () => TaskStatusCheckPartner[];
  /** Sends a question as HubBot and returns the message id, or null when it did not go out. */
  sendQuestion: (botId: string, text: string) => number | null;
  onTaskChanged: (taskId: number, change: { status: string; verdict: string; summary: string }) => void;
  queueBriefing: (item: { taskId: number; botId: string | null; title: string; summary: string; dedupKey: string }) => void;
  scheduleSyncActor: string;
  hubBotId: string;
  settings: {
    intervalMs: number;
    settleMs: number;
    replyWaitMs: number;
    openCooldownMs?: number;
    overdueCheckInMs?: number;
    maxFollowups?: number;
  };
}

type OverdueInfo = {
  anchorAt: string | null;
  wakeLimited: boolean;
  lastWakeupAt: string | null;
};

type Candidate = {
  task: TaskStatusCheckTaskRow;
  why: "schedule_ended" | "overdue_open" | "priority_checkin" | "review" | "done";
  check: CheckRow | null;
  /** Newest report this look covers. */
  newest: string;
  asked: Asked[];
  partners: TaskStatusCheckPartner[];
  proactive: boolean;
  overdue: OverdueInfo;
};

type LinkedRow = {
  bot_id: string; status: string; summary: string; next_action: string;
  needs_ceo_decision: number; poison_flagged: number; updated_at: string;
};

type LogLine = { by: string; text: string; kind?: "reply"; at?: string };

/** `clean`: the bot's own report says it went well and leaves nothing for a person. */
type Answer = { verdict: TaskStatusVerdict; reason: string; clean: boolean; ask: { bot_id: string; question: string } | null };

function iso(ms: number): string {
  return new Date(ms).toISOString();
}

function clip(text: string, max: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= max ? flat : `${flat.slice(0, max - 1)}…`;
}

function tail(text: string, max: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= max ? flat : `…${flat.slice(flat.length - max + 1)}`;
}

/** A title without the date some rounds carry ("12-26 check", "check (12월 26일)"). */
function routineTitle(title: string): string {
  return title
    .replace(/(?<![\w./-])(\d{4}[-/])?\d{2}[-/]\d{2}(?![\w/-])/g, " ")
    .replace(/(\d{4}년\s*)?\d{1,2}월\s*\d{1,2}일/g, " ")
    .replace(/[\s()[\]]+/g, " ")
    .trim()
    .toLowerCase();
}

function idList(raw: string): string[] {
  try {
    const parsed = JSON.parse(raw || "[]");
    return Array.isArray(parsed) ? parsed.map((item) => String(item).trim()).filter(Boolean) : [];
  } catch {
    return [];
  }
}

export function ensureTaskStatusCheckSchema(db: Database): void {
  const columns = new Set((db.query("PRAGMA table_info(tasks)").all() as Array<{ name: string }>).map((c) => c.name));
  if (!columns.has("status_changed_at")) db.run("ALTER TABLE tasks ADD COLUMN status_changed_at TEXT");
  if (!columns.has("status_changed_by")) db.run("ALTER TABLE tasks ADD COLUMN status_changed_by TEXT");
  // A trigger, so every writer is covered. Who changed it is set by the writer
  // right after; an unknown writer stays NULL and counts as a person.
  db.run(`CREATE TRIGGER IF NOT EXISTS tasks_status_changed
    AFTER UPDATE OF status ON tasks WHEN NEW.status IS NOT OLD.status
    BEGIN
      UPDATE tasks SET status_changed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), status_changed_by = NULL
       WHERE id = NEW.id;
    END`);
  db.run(`CREATE TABLE IF NOT EXISTS task_status_checks (
    task_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'due',
    next_at TEXT NOT NULL,
    deadline_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    seen_at TEXT NOT NULL DEFAULT '',
    asked_for TEXT NOT NULL DEFAULT '',
    asked_json TEXT NOT NULL DEFAULT '[]',
    followup_count INTEGER NOT NULL DEFAULT 0,
    last_followup_at TEXT NOT NULL DEFAULT '',
    checked_at TEXT NOT NULL DEFAULT '',
    escalated_for TEXT NOT NULL DEFAULT ''
  )`);
  const checkColumns = new Set((db.query("PRAGMA table_info(task_status_checks)").all() as Array<{ name: string }>).map((c) => c.name));
  if (!checkColumns.has("followup_count")) db.run("ALTER TABLE task_status_checks ADD COLUMN followup_count INTEGER NOT NULL DEFAULT 0");
  if (!checkColumns.has("last_followup_at")) db.run("ALTER TABLE task_status_checks ADD COLUMN last_followup_at TEXT NOT NULL DEFAULT ''");
  if (!checkColumns.has("checked_at")) db.run("ALTER TABLE task_status_checks ADD COLUMN checked_at TEXT NOT NULL DEFAULT ''");
  if (!checkColumns.has("escalated_for")) db.run("ALTER TABLE task_status_checks ADD COLUMN escalated_for TEXT NOT NULL DEFAULT ''");
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_from ON messages(from_id, id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_bot_schedule_series_task ON bot_schedule_series(task_id, active)");
}

/** Opens every question to a partner bot; the partner is asked to answer it as a quoted reply. */
export const TASK_STATUS_QUESTION_PREFIX = "[업무 확인 요청 · #";

export function createTaskStatusCheckModule(deps: TaskStatusCheckDeps) {
  const { db, settings } = deps;
  let running = false;
  let timer: ReturnType<typeof setInterval> | null = null;

  const enabled = (): boolean => settings.intervalMs > 0 && deps.isReady();

  function getTask(id: number): TaskStatusCheckTaskRow | null {
    return db.query("SELECT * FROM tasks WHERE id = ?").get(id) as TaskStatusCheckTaskRow | null;
  }

  function getCheck(id: number): CheckRow | null {
    return db.query("SELECT * FROM task_status_checks WHERE task_id = ?").get(id) as CheckRow | null;
  }

  function saveCheck(id: number, patch: Partial<Omit<CheckRow, "task_id">>): void {
    const next = {
      state: "idle", next_at: "", deadline_at: null, attempts: 0, seen_at: "", asked_for: "", asked_json: "[]",
      followup_count: 0, last_followup_at: "", checked_at: "", escalated_for: "",
      ...(getCheck(id) ?? {}), ...patch,
    } as CheckRow;
    db.run(
      `INSERT INTO task_status_checks (task_id, state, next_at, deadline_at, attempts, seen_at, asked_for, asked_json, followup_count, last_followup_at, checked_at, escalated_for)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(task_id) DO UPDATE SET state = excluded.state, next_at = excluded.next_at,
         deadline_at = excluded.deadline_at, attempts = excluded.attempts,
         seen_at = excluded.seen_at, asked_for = excluded.asked_for, asked_json = excluded.asked_json,
         followup_count = excluded.followup_count, last_followup_at = excluded.last_followup_at,
         checked_at = excluded.checked_at, escalated_for = excluded.escalated_for`,
      [
        id, next.state, next.next_at, next.deadline_at, next.attempts, next.seen_at, next.asked_for, next.asked_json,
        next.followup_count, next.last_followup_at, next.checked_at, next.escalated_for,
      ],
    );
  }

  /** Called by the schedule sync, inside its transaction, when a bot closed the last schedule. */
  function request(taskId: number, nowIso: string): void {
    const task = getTask(taskId);
    const settle = priorityDurationMs(task?.priority, settings.settleMs, HIGH_PRIORITY_MIN_SETTLE_MS);
    saveCheck(taskId, {
      state: "due",
      next_at: iso(Date.parse(nowIso) + settle),
      deadline_at: null,
      attempts: 0,
      asked_json: "[]",
      followup_count: 0,
      last_followup_at: "",
    });
  }

  function openScheduleCount(taskId: number): number {
    return Number((db.query(
      `SELECT (SELECT COUNT(*) FROM bot_schedules WHERE task_id = ?1 AND status IN ('pending', 'hold', 'deferred'))
            + (SELECT COUNT(*) FROM bot_schedule_series WHERE task_id = ?1 AND active = 1) AS cnt`,
    ).get(taskId) as { cnt: number }).cnt);
  }

  /**
   * Open schedules still actively carrying the task forward. Excludes past-due
   * pending schedules that hit `max_wakeups_reached`, because the wakeup loop
   * will never wake them again, and slots put off to a time more than a day ago.
   */
  function carryingScheduleCount(taskId: number, nowIso: string): number {
    return Number((db.query(
      `SELECT (SELECT COUNT(*) FROM bot_schedules
                WHERE task_id = ?1
                  AND status IN ('pending', 'hold', 'deferred')
                  AND NOT (status = 'pending' AND scheduled_at <= ?2 AND COALESCE(last_wakeup_skip_reason, '') = 'max_wakeups_reached')
                  AND NOT (status = 'deferred' AND scheduled_at <= ?3 AND updated_at <= ?3))
            + (SELECT COUNT(*) FROM bot_schedule_series WHERE task_id = ?1 AND active = 1) AS cnt`,
    ).get(taskId, nowIso, iso(Date.parse(nowIso) - DAY_MS)) as { cnt: number }).cnt);
  }

  function overdueInfo(task: TaskStatusCheckTaskRow, nowIso: string): OverdueInfo {
    if (task.status !== "queued" && task.status !== "in_progress") {
      return { anchorAt: null, wakeLimited: false, lastWakeupAt: null };
    }
    if (carryingScheduleCount(task.id, nowIso) > 0) {
      return { anchorAt: null, wakeLimited: false, lastWakeupAt: null };
    }
    const wakeLimitedRow = db.query(
      `SELECT scheduled_at, last_wakeup_at FROM bot_schedules
        WHERE task_id = ?1 AND status = 'pending' AND scheduled_at <= ?2
          AND COALESCE(last_wakeup_skip_reason, '') = 'max_wakeups_reached'
        ORDER BY scheduled_at DESC, id DESC LIMIT 1`,
    ).get(task.id, nowIso) as { scheduled_at: string; last_wakeup_at: string | null } | null;
    if (wakeLimitedRow) {
      return {
        anchorAt: wakeLimitedRow.scheduled_at,
        wakeLimited: true,
        lastWakeupAt: wakeLimitedRow.last_wakeup_at ?? null,
      };
    }
    const pastDoneRow = db.query(
      `SELECT MAX(scheduled_at) AS at FROM bot_schedules
        WHERE task_id = ?1 AND status = 'done' AND scheduled_at <= ?2`,
    ).get(task.id, nowIso) as { at: string | null } | null;
    if (pastDoneRow?.at) {
      return { anchorAt: pastDoneRow.at, wakeLimited: false, lastWakeupAt: null };
    }
    if (task.due_at && task.due_at <= nowIso) {
      return { anchorAt: task.due_at, wakeLimited: false, lastWakeupAt: null };
    }
    return { anchorAt: null, wakeLimited: false, lastWakeupAt: null };
  }

  function openCooldownFor(priority: string | null | undefined): number {
    return priorityDurationMs(priority, settings.openCooldownMs ?? OPEN_COOLDOWN_MS, HIGH_PRIORITY_MIN_COOLDOWN_MS);
  }

  function overdueCadenceFor(priority: string | null | undefined): number {
    return priorityDurationMs(priority, settings.overdueCheckInMs ?? OVERDUE_CHECKIN_MS, HIGH_PRIORITY_MIN_OVERDUE_MS);
  }

  function replyWaitFor(priority: string | null | undefined): number {
    return priorityDurationMs(priority, settings.replyWaitMs, HIGH_PRIORITY_MIN_REPLY_WAIT_MS);
  }

  function maxFollowupsCap(): number {
    return Math.max(0, settings.maxFollowups ?? MAX_PROACTIVE_FOLLOWUPS);
  }

  type StateRow = { topic: string; status: string; summary: string; next_action: string; task_id: number | null; updated_at: string };

  /** The assignees' newest ledger rows that belong to this task or to no task. */
  function ledgerRows(task: TaskStatusCheckTaskRow, since: string, limit: number): StateRow[] {
    const bots = idList(task.assignees_json);
    if (!bots.length) return [];
    return db.query(
      `SELECT topic, status, summary, next_action, task_id, updated_at FROM shared_states
        WHERE superseded_by IS NULL AND updated_at > ?
          AND (task_id = ? OR (task_id IS NULL AND bot_id IN (${bots.map(() => "?").join(", ")})))
        ORDER BY (task_id IS NOT NULL) DESC, updated_at DESC LIMIT ?`,
    ).all(since, task.id, ...bots, limit) as StateRow[];
  }

  function replies(task: TaskStatusCheckTaskRow): UpdateEntry[] {
    const bots = new Set(idList(task.assignees_json));
    return deps.parseUpdates(task.updates_json).filter((entry) => entry.kind === "reply" && bots.has(entry.by));
  }

  function parseAsked(check: CheckRow | null): Asked[] {
    try {
      const parsed = JSON.parse(check?.asked_json || "[]");
      return Array.isArray(parsed) ? parsed as Asked[] : [];
    } catch {
      return [];
    }
  }

  /**
   * What a partner wrote to HubBot since the question, oldest first. All of its
   * newest messages, because "checking" often comes before the real answer.
   * `quoted`: it replied to the question itself, so it is no other report.
   */
  function partnerAnswer(asked: Asked): { text: string; at: string; quoted: boolean } | null {
    const rows = db.query(
      `SELECT text, sent_at AS at, (reply_to_id IS ?2 AND COALESCE(reply_to_inferred, 0) = 0) AS quoted FROM messages
        WHERE from_id = ?1 AND id > ?2 AND (reply_to_id = ?2 OR to_id = ?3)
        ORDER BY id DESC LIMIT 3`,
    ).all(asked.bot_id, asked.message_id, deps.hubBotId) as Array<{ text: string; at: string; quoted: number }>;
    if (!rows.length) return null;
    return {
      text: rows.map((row) => tail(row.text, 600)).reverse().join(" / "),
      at: rows[0]!.at,
      quoted: rows.some((row) => row.quoted === 1),
    };
  }

  function newestAnswerAt(asked: Asked[], since: string): string {
    return asked.map((item) => partnerAnswer(item)?.at ?? "").filter((at) => at > since).sort().at(-1) ?? "";
  }

  /** True when this message is a question of this check to that bot. */
  function isQuestion(botId: string, messageId: number): boolean {
    return db.query(
      `SELECT 1 FROM task_status_checks c, json_each(c.asked_json) q
        WHERE json_extract(q.value, '$.bot_id') = ? AND json_extract(q.value, '$.message_id') = ? LIMIT 1`,
    ).get(botId, messageId) !== null;
  }

  /** Still inside the time a partner has to answer. */
  function partnerHasTime(check: CheckRow | null, nowMs: number): boolean {
    return check?.state === "waiting" && check.deadline_at !== null && check.deadline_at > iso(nowMs);
  }

  /** Time of the newest report after `since`; "" when there is none. */
  function newestReportAt(task: TaskStatusCheckTaskRow, since: string, onlyOpen: boolean): string {
    const times = replies(task).map((entry) => entry.at);
    for (const row of ledgerRows(task, since, 20)) {
      if (!onlyOpen || row.status === "in_progress" || row.status === "blocked") times.push(row.updated_at);
    }
    return times.filter((at) => at > since).sort().at(-1) ?? "";
  }

  function setByPerson(task: TaskStatusCheckTaskRow): boolean {
    return !task.status_changed_by || task.status_changed_by === "human";
  }

  /** Bots already involved in this task first, so a long list never cuts them off. */
  function rankPartners(task: TaskStatusCheckTaskRow, partners: TaskStatusCheckPartner[]): TaskStatusCheckPartner[] {
    const assignees = new Set(idList(task.assignees_json));
    const involved = new Set(deps.parseUpdates(task.updates_json).map((entry) => entry.by));
    const rank = (bot: TaskStatusCheckPartner) => (assignees.has(bot.id) ? 0 : involved.has(bot.id) ? 1 : 2);
    return [...partners].sort((a, b) => rank(a) - rank(b)).slice(0, PARTNER_LIST_MAX);
  }

  function collect(nowMs: number): Candidate[] {
    const now = iso(nowMs);
    const out: Candidate[] = [];
    let partners: TaskStatusCheckPartner[] | null = null;
    adoptUnwatched(now);

    const open = db.query(
      "SELECT * FROM task_status_checks WHERE state IN ('due', 'waiting') ORDER BY next_at ASC, task_id ASC",
    ).all() as CheckRow[];
    const maxFollowups = maxFollowupsCap();
    for (const check of open) {
      const task = getTask(check.task_id);
      // Somebody settled it, or an active schedule still carries the work on.
      if (!task || (task.status !== "queued" && task.status !== "in_progress") || carryingScheduleCount(task.id, now) > 0) {
        saveCheck(check.task_id, { state: "idle", deadline_at: null, attempts: 0, followup_count: 0, last_followup_at: "" });
        continue;
      }
      if (check.next_at > now) continue;
      const asked = parseAsked(check);
      const newest = [newestReportAt(task, check.seen_at, false), newestAnswerAt(asked, check.seen_at)].sort().at(-1) ?? "";
      const expired = check.deadline_at !== null && check.deadline_at <= now;
      const overdue = overdueInfo(task, now);
      let proactive = false;
      let why: Candidate["why"] = "schedule_ended";
      if (check.state === "due") {
        // Wake-limited or past-due adopted tasks run as `overdue_open`; freshly closed schedules stay `schedule_ended`.
        if (overdue.wakeLimited || (overdue.anchorAt !== null && check.seen_at === "" && check.checked_at === "")) {
          why = "overdue_open";
          proactive = true;
        }
      } else if (check.state === "waiting" && !newest && !expired) {
        const cooldownMs = openCooldownFor(task.priority);
        const cadenceMs = overdueCadenceFor(task.priority);
        const lastFollowupMs = Date.parse(check.last_followup_at || "");
        const withinCooldown = Number.isFinite(lastFollowupMs) && (nowMs - lastFollowupMs) < cooldownMs;
        const lastActivityMs = Math.max(
          Number.isFinite(lastFollowupMs) ? lastFollowupMs : 0,
          Date.parse(check.checked_at || "") || 0,
          Date.parse(check.seen_at || "") || 0,
        );
        const staleEnough = (overdue.wakeLimited && check.followup_count === 0)
          || (nowMs - lastActivityMs >= cadenceMs);
        const eligible = maxFollowups > 0
          && check.followup_count < maxFollowups
          && !withinCooldown
          && staleEnough
          && (overdue.anchorAt !== null || isHighPriorityTask(task.priority));
        if (!eligible) continue;
        proactive = true;
        why = overdue.anchorAt !== null ? "overdue_open" : "priority_checkin";
      }
      const tried = new Set(asked.map((item) => item.bot_id));
      partners ??= deps.listPartners();
      // One question at a time: the next partner waits until this one replied or ran out of time.
      const last = asked.at(-1);
      const mayAsk = asked.length < MAX_PARTNERS_ASKED
        && (!last || !partnerHasTime(check, nowMs) || partnerAnswer(last)?.quoted === true);
      out.push({
        task, why, check, newest: newest || check.seen_at, asked,
        partners: mayAsk ? rankPartners(task, partners.filter((bot) => !tried.has(bot.id))) : [],
        proactive,
        overdue,
      });
    }

    const settled = db.query(
      `SELECT * FROM tasks
        WHERE status_changed_at IS NOT NULL
          AND (status = 'review' OR (status = 'done' AND status_changed_at >= ?))
        ORDER BY status_changed_at DESC LIMIT 200`,
    ).all(iso(nowMs - DONE_LOOKBACK_MS)) as TaskStatusCheckTaskRow[];
    for (const task of settled) {
      const isReview = task.status === "review";
      if (isReview && setByPerson(task)) continue;
      const check = getCheck(task.id);
      const changedAt = task.status_changed_at ?? "";
      if (!isReview && check?.asked_for === changedAt) continue;
      if (check && check.next_at > now && (check.attempts > 0 || check.seen_at > changedAt)) continue;
      const since = check && check.seen_at > changedAt ? check.seen_at : changedAt;
      const asked = isReview ? parseAsked(check) : [];
      const newest = [newestReportAt(task, since, true), newestAnswerAt(asked, since)].sort().at(-1) ?? "";
      if (newest) {
        out.push({
          task, why: isReview ? "review" : "done", check, newest, asked, partners: [],
          proactive: false, overdue: { anchorAt: null, wakeLimited: false, lastWakeupAt: null },
        });
      }
    }
    const isSettled = (why: Candidate["why"]) => why === "review" || why === "done";
    out.sort((a, b) =>
      (taskPriorityRank(a.task.priority) - taskPriorityRank(b.task.priority))
      || ((isSettled(a.why) ? 1 : 0) - (isSettled(b.why) ? 1 : 0))
      || (a.check?.next_at ?? "").localeCompare(b.check?.next_at ?? "")
      || (a.task.id - b.task.id),
    );
    return out.slice(0, TASK_STATUS_CHECK_BATCH);
  }

  function evidence(candidate: Candidate, nowMs: number): Record<string, unknown> {
    const { task } = candidate;
    const text = (value: string | null | undefined, max: number) => deps.redact(clip(value ?? "", max));
    const bots = idList(task.assignees_json);
    const since = iso(nowMs - 2 * DAY_MS);
    // The log keeps a short cut of each report, so the newest one goes in full.
    const latest = task.latest_message_id
      ? db.query("SELECT from_id, text, sent_at FROM messages WHERE id = ?").get(task.latest_message_id) as
        { from_id: string; text: string; sent_at: string } | null
      : null;
    const closed = db.query(
      `SELECT title, details, defer_reason, last_wakeup_skip_reason, updated_at FROM bot_schedules
        WHERE task_id = ? AND (status = 'done' OR COALESCE(last_wakeup_skip_reason, '') = 'max_wakeups_reached')
        ORDER BY updated_at DESC, id DESC LIMIT 3`,
    ).all(task.id) as Array<{ title: string; details: string; defer_reason: string; last_wakeup_skip_reason: string | null; updated_at: string }>;
    const upcoming = bots.length ? db.query(
      `SELECT title, task_id, scheduled_at FROM bot_schedules
        WHERE bot_id IN (${bots.map(() => "?").join(", ")}) AND status = 'pending' AND task_id IS NOT ?
        ORDER BY scheduled_at ASC LIMIT 5`,
    ).all(...bots, task.id) as Array<{ title: string; task_id: number | null; scheduled_at: string }> : [];
    return {
      task_id: task.id,
      why: candidate.why,
      priority: task.priority ?? "normal",
      due_at: task.due_at ?? null,
      overdue_open: candidate.overdue.anchorAt !== null,
      overdue_anchor_at: candidate.overdue.anchorAt,
      wake_limited: candidate.overdue.wakeLimited,
      followup_count: candidate.check?.followup_count ?? 0,
      title: text(task.title, 140),
      description: text(task.description, 600),
      status: task.status,
      status_changed_at: task.status_changed_at ?? null,
      assignees: bots.map((id) => deps.peerLabel(id)),
      log: deps.parseUpdates(task.updates_json).slice(-10).map((entry) => ({
        at: entry.at, by: entry.by === deps.scheduleSyncActor ? "hub" : deps.peerLabel(entry.by), kind: entry.kind, text: text(entry.text, 240),
      })),
      latest_report: latest && bots.includes(latest.from_id)
        ? { at: latest.sent_at, by: deps.peerLabel(latest.from_id), text: deps.redact(tail(latest.text, 1_200)) }
        : null,
      ledger: ledgerRows(task, since, 6).map((row) => ({
        at: row.updated_at, topic: text(row.topic, 100), status: row.status,
        summary: text(row.summary, 400), next_action: text(row.next_action, 200),
        linked_to_this_task: row.task_id === task.id,
      })),
      ended_schedules: closed.map((row) => ({
        at: row.updated_at, title: text(row.title, 140),
        note: deps.redact(tail(`${row.last_wakeup_skip_reason === "max_wakeups_reached" ? "[max_wakeups_reached] " : ""}${row.defer_reason} ${row.details}`, 500)),
      })),
      asked_partners: candidate.asked.map((item) => ({
        name: deps.peerLabel(item.bot_id), asked_at: item.at, question: item.question,
        answer: deps.redact(tail(partnerAnswer(item)?.text ?? "", 800)) || null,
      })),
      partners: candidate.partners.map((bot) => ({
        bot_id: bot.id, name: bot.name, does: deps.redact(clip(bot.hint, 200)), assigned: bots.includes(bot.id),
      })),
      other_tasks_next_schedules: upcoming.map((row) => ({ at: row.scheduled_at, title: text(row.title, 100), task_id: row.task_id })),
    };
  }

  /** Time of the round that just ended; "" when no schedule of this task ended. */
  function roundStart(taskId: number): string {
    return (db.query("SELECT MAX(scheduled_at) AS at FROM bot_schedules WHERE task_id = ? AND status = 'done'")
      .get(taskId) as { at: string | null }).at ?? "";
  }

  /**
   * One of the rounds HubBot books again and again: it made them all, for the
   * same bots, under the same title. A task of a person, or a one-off, is none.
   */
  function isRoutineRound(task: TaskStatusCheckTaskRow, nowMs: number): boolean {
    if (task.created_by !== deps.hubBotId || !idList(task.assignees_json).length) return false;
    const title = routineTitle(task.title);
    if (title.length < ROUTINE_TITLE_MIN) return false;
    const others = db.query(
      `SELECT title FROM tasks t
        WHERE id != ? AND created_by = ? AND assignees_json = ? AND created_at >= ?
          AND EXISTS (SELECT 1 FROM bot_schedules s WHERE s.task_id = t.id)`,
    ).all(task.id, deps.hubBotId, task.assignees_json, iso(nowMs - ROUTINE_LOOKBACK_MS)) as Array<{ title: string }>;
    return others.filter((row) => routineTitle(row.title) === title).length >= ROUTINE_MIN_OTHER_ROUNDS;
  }

  /** What the ledger holds for this task since `since`, newest first. A superseded row was settled by the one after it. */
  function linkedRows(task: TaskStatusCheckTaskRow, since: string): LinkedRow[] {
    return db.query(
      `SELECT bot_id, status, summary, next_action, needs_ceo_decision, poison_flagged, updated_at FROM shared_states
        WHERE superseded_by IS NULL AND updated_at >= ? AND task_id = ?
        ORDER BY updated_at DESC, id DESC`,
    ).all(since, task.id) as LinkedRow[];
  }

  /** The assignee's "done" in the ledger, as a log line. A bot that writes only there leaves no reply on the task. */
  function ledgerReport(task: TaskStatusCheckTaskRow, rows: LinkedRow[]): LogLine | null {
    const bots = idList(task.assignees_json);
    const row = rows.find((item) => item.status === "done" && !item.poison_flagged && bots.includes(item.bot_id));
    return row
      ? {
        by: row.bot_id, at: row.updated_at, kind: "reply",
        text: deps.redact(`${row.summary}${row.next_action ? ` / 다음: ${row.next_action}` : ""}`),
      }
      : null;
  }

  /**
   * The assignee's own report of this round, or null when a person has to look:
   * nobody reported, or something linked to the task is blocked or waits for a
   * decision. What the report says is HubBot's to judge (`clean`).
   */
  function routineReport(candidate: Candidate, nowMs: number): LogLine | null {
    const { task } = candidate;
    const since = roundStart(task.id);
    const bots = idList(task.assignees_json);
    if (!since || !isRoutineRound(task, nowMs)) return null;
    const rows = linkedRows(task, since);
    if (rows.some((row) => row.status === "blocked" || row.status === "dropped" || row.needs_ceo_decision || row.poison_flagged)) return null;
    const ledger = ledgerReport(task, rows);
    if (ledger) return ledger;
    const reply = replies(task).filter((entry) => entry.at >= since).at(-1);
    if (reply) return { by: reply.by, at: reply.at, kind: "reply", text: reply.text };
    const asked = candidate.asked.filter((item) => bots.includes(item.bot_id)).at(-1);
    const answer = asked ? partnerAnswer(asked) : null;
    return asked && answer ? { by: asked.bot_id, at: answer.at, kind: "reply", text: deps.redact(answer.text) } : null;
  }

  /**
   * The assignee's last word on a task HubBot made itself, or null when something
   * linked to it is blocked or waits for a person. Like the corrections of the
   * organization review, HubBot closes what it made. What a person made goes to `review`.
   */
  function ownReport(task: TaskStatusCheckTaskRow): LogLine | null {
    if (linkedRows(task, task.created_at).some((row) => row.status === "blocked" || row.needs_ceo_decision || row.poison_flagged)) return null;
    const reply = replies(task).at(-1);
    return reply ? { by: reply.by, at: reply.at, kind: "reply", text: reply.text } : null;
  }

  /** Puts a report on the task's log, where the app reads it, unless the bot wrote there since. */
  function withReport(task: TaskStatusCheckTaskRow, report: LogLine | null): LogLine[] {
    return !report || replies(task).some((entry) => entry.at >= (report.at ?? "")) ? [] : [report];
  }

  /** Writes a status and its log lines, unless the task changed since `task` was read. */
  function writeStatus(
    task: TaskStatusCheckTaskRow,
    status: string,
    lines: LogLine[],
    opts: { verdict: string; summary: string },
  ): boolean {
    // `updated_at` is the clock the stalled-bot check reads. Keeping a task in
    // progress is not progress, so that alone never restarts the clock.
    const touch = status === "review" || status === "done" || task.status === "review" || task.status === "done";
    const now = new Date().toISOString();
    let updates = task.updates_json ?? "[]";
    for (const line of lines) updates = deps.appendUpdate(updates, { at: line.at ?? now, by: line.by, kind: line.kind ?? "status", text: line.text });
    const changed = db.transaction(() => {
      const written = db.run(
        `UPDATE tasks SET status = ?1, updates_json = ?2, updated_at = ?3,
                completed_at = CASE WHEN ?1 = 'done' THEN COALESCE(completed_at, ?3) ELSE NULL END,
                responded_json = CASE WHEN status IN ('review', 'done') AND ?1 = 'in_progress' THEN '[]' ELSE responded_json END,
                revision = COALESCE(revision, 1) + 1, version = version + 1
          WHERE id = ?4 AND version = ?5`,
        [status, updates, touch ? now : task.updated_at, task.id, Number(task.version ?? 1)],
      );
      // Bun before 1.4 counts the trigger's write too, so a success may read as 2.
      if (Number(written.changes) < 1) return false;
      db.run("UPDATE tasks SET status_changed_by = ? WHERE id = ? AND status_changed_by IS NULL AND ? != ?",
        [deps.hubBotId, task.id, status, task.status]);
      if (status === "done") {
        db.run("UPDATE chat_rooms SET status = 'completed', completed_at = ?1, updated_at = ?1 WHERE id = ?2 AND deleted = 0", [now, `task:${task.id}`]);
      } else if (task.status === "done") {
        db.run("UPDATE chat_rooms SET status = 'active', completed_at = NULL, updated_at = ? WHERE id = ? AND deleted = 0", [now, `task:${task.id}`]);
      }
      return true;
    })();
    if (changed) deps.onTaskChanged(task.id, { status, verdict: opts.verdict, summary: opts.summary });
    return changed;
  }

  /** `reason` null: nobody could tell, so the log says only that the schedules ended. */
  function toReview(task: TaskStatusCheckTaskRow, reason: string | null): boolean {
    const lines = reason === null
      ? [{ by: deps.scheduleSyncActor, text: "연결된 일정이 모두 끝나 완료 확인 대기" }]
      : [
        ...withReport(task, ledgerReport(task, linkedRows(task, roundStart(task.id)))),
        { by: deps.scheduleSyncActor, text: "허브봇 확인: 남은 일 없음" },
        { by: deps.hubBotId, text: `근거: ${reason}` },
      ];
    return writeStatus(task, "review", lines, {
      verdict: reason === null ? "no_answer" : "finished", summary: "완료 확인 대기",
    });
  }

  /**
   * A routine round the bot finished: done, with the report it rests on.
   * This is the one planned exception to the rule that only a person completes
   * a task with `auto_created = 0` (the 403 in `handlePatchTask`). A person
   * allowed it by letting HubBot act without asking (`mayFinishRoutines`).
   */
  function toDone(task: TaskStatusCheckTaskRow, report: LogLine, reason: string, what = "문제 없이 끝난 반복 루틴이라 완료함"): boolean {
    return writeStatus(task, "done", [
      ...withReport(task, report),
      { by: deps.scheduleSyncActor, text: `허브봇 확인: ${what}` },
      { by: deps.hubBotId, text: `근거: ${reason}` },
    ], { verdict: "finished", summary: "완료" });
  }

  function toInProgress(task: TaskStatusCheckTaskRow, reason: string): boolean {
    return writeStatus(task, "in_progress", [
      { by: deps.scheduleSyncActor, text: `허브봇 확인: 아직 남은 일이 있어 진행 중 · ${reason}` },
    ], { verdict: "working", summary: "아직 남은 일이 있어 진행 중" });
  }

  /** Asks the partner HubBot picked. False when it picked nobody on the list. */
  function askPartner(candidate: Candidate, ask: Answer["ask"], nowMs: number): boolean {
    const { task } = candidate;
    const partner = ask ? candidate.partners.find((bot) => bot.id === ask.bot_id) : undefined;
    if (!ask || !partner) return false;
    const messageId = deps.sendQuestion(
      partner.id,
      `${TASK_STATUS_QUESTION_PREFIX}${task.id} ${deps.redact(clip(task.title, 80))}]\n${ask.question}\n(이 메시지에 답글로, 아는 만큼만 답해 주세요. 새 작업은 시작하지 않아도 됩니다.)`,
    );
    if (messageId === null) return false;
    const asked: Asked[] = [...candidate.asked, { bot_id: partner.id, message_id: messageId, at: iso(nowMs), question: ask.question }];
    saveCheck(task.id, {
      state: "waiting", attempts: 0, seen_at: candidate.newest || iso(nowMs), next_at: iso(nowMs),
      deadline_at: iso(nowMs + replyWaitFor(task.priority)), asked_json: JSON.stringify(asked),
      checked_at: iso(nowMs),
      ...(candidate.proactive ? { followup_count: (candidate.check?.followup_count ?? 0) + 1, last_followup_at: iso(nowMs) } : {}),
    });
    return true;
  }

  function escalateOverdueOnce(candidate: Candidate, reason: string): string {
    const { task, overdue } = candidate;
    const anchor = overdue.anchorAt ?? "";
    if (!anchor || candidate.check?.escalated_for === anchor) return candidate.check?.escalated_for ?? "";
    const bot = idList(task.assignees_json)[0] ?? null;
    const detail = overdue.wakeLimited
      ? `${clip(task.title, 80)}: 예정 일정 깨우기 한도에 도달했지만 업무가 아직 열려 있습니다.${reason ? ` (${reason})` : ""}`
      : `${clip(task.title, 80)}: 예정 일정이 지났지만 업무가 아직 미완료 상태입니다.${reason ? ` (${reason})` : ""}`;
    deps.queueBriefing({
      taskId: task.id,
      botId: bot,
      title: overdue.wakeLimited ? `일정 응답 한도 도달 · 업무 #${task.id} 미완료` : `기한 지난 미완료 업무 #${task.id} 확인 필요`,
      summary: detail,
      dedupKey: `overdue-open:${task.id}:${anchor}`,
    });
    return anchor;
  }

  function apply(candidate: Candidate, answer: Answer, nowMs: number): void {
    const { task, why, newest } = candidate;
    const { verdict, reason } = answer;
    const nowIso = iso(nowMs);
    const cooldownMs = openCooldownFor(task.priority);
    const maxFollowups = maxFollowupsCap();
    const seen = { seen_at: newest || nowIso, checked_at: nowIso, attempts: 0, asked_json: "[]" };
    if (why === "schedule_ended" || why === "overdue_open" || why === "priority_checkin") {
      if (verdict === "finished") {
        const mayFinish = answer.clean && deps.mayFinishRoutines();
        const report = mayFinish ? routineReport(candidate, nowMs) : null;
        const own = mayFinish && !report && task.auto_created === 1 ? ownReport(task) : null;
        if (report ? toDone(task, report, reason) : own ? toDone(task, own, reason, "허브봇이 만든 업무를 담당이 끝내 완료함") : toReview(task, reason)) {
          saveCheck(task.id, { ...seen, state: "idle", deadline_at: null, followup_count: 0, last_followup_at: "" });
        }
        return;
      }
      if (verdict === "working") {
        // Open work without an active schedule: look again on a new report or bounded cadence.
        const nextFollowups = candidate.proactive ? (candidate.check?.followup_count ?? 0) + 1 : 0;
        const lastFollowupAt = candidate.proactive ? nowIso : "";
        let escalatedFor = candidate.check?.escalated_for ?? "";
        if (candidate.proactive && nextFollowups >= maxFollowups && candidate.overdue.anchorAt) {
          escalatedFor = escalateOverdueOnce(candidate, reason);
        }
        if (toInProgress(task, reason)) {
          saveCheck(task.id, {
            ...seen,
            state: "waiting",
            next_at: iso(nowMs + cooldownMs),
            deadline_at: null,
            followup_count: nextFollowups,
            last_followup_at: lastFollowupAt,
            escalated_for: escalatedFor,
          });
        }
        return;
      }
      if (askPartner(candidate, answer.ask, nowMs)) return;
      if (partnerHasTime(candidate.check, nowMs)) {
        // Something else arrived meanwhile. The partner keeps its time to answer.
        saveCheck(task.id, { attempts: 0, seen_at: seen.seen_at, checked_at: nowIso });
        return;
      }
      if (why === "priority_checkin") {
        // Proactive check-in on an unscheduled high/urgent task stays open and bounded rather than prematurely closing to review.
        saveCheck(task.id, {
          ...seen,
          state: "waiting",
          next_at: iso(nowMs + cooldownMs),
          deadline_at: null,
          followup_count: (candidate.check?.followup_count ?? 0) + 1,
          last_followup_at: nowIso,
          asked_json: JSON.stringify(candidate.asked),
        });
        return;
      }
      const escalatedFor = candidate.overdue.wakeLimited
        ? escalateOverdueOnce(candidate, reason)
        : (candidate.overdue.anchorAt ?? candidate.check?.escalated_for ?? "");
      const reviewNote = candidate.overdue.wakeLimited
        ? (reason || "일정 깨우기 한도 도달 후 미완료 상태")
        : null;
      if (toReview(task, reviewNote)) {
        saveCheck(task.id, {
          ...seen,
          state: "idle",
          deadline_at: null,
          asked_json: JSON.stringify(candidate.asked),
          followup_count: maxFollowups,
          last_followup_at: nowIso,
          escalated_for: escalatedFor,
        });
      }
      return;
    }
    const isReview = why === "review";
    const byPerson = !isReview && setByPerson(task);
    const reviewCooldown = priorityDurationMs(task.priority, REVIEW_COOLDOWN_MS, HIGH_PRIORITY_MIN_COOLDOWN_MS);
    const patch: Partial<CheckRow> = {
      ...seen, state: "idle", next_at: iso(nowMs + (isReview ? reviewCooldown : DONE_COOLDOWN_MS)),
      followup_count: 0, last_followup_at: "",
    };
    if (verdict === "working" && byPerson) {
      // A person closed it. Their word stands; mention it once per closing.
      const bot = idList(task.assignees_json)[0] ?? null;
      deps.queueBriefing({
        taskId: task.id,
        botId: bot,
        title: `완료한 업무 #${task.id}에 남은 일이 있어 보임`,
        summary: `${clip(task.title, 80)}: ${reason} 계속할 일이면 다시 진행 중으로 돌릴지 대표님께 한 번 여쭙니다.`,
        dedupKey: `task-status-check:${task.id}:${task.status_changed_at ?? ""}`,
      });
      patch.asked_for = task.status_changed_at ?? "";
    } else if (verdict === "working") {
      if (!toInProgress(task, reason)) return;
      // From here on it is open work without a schedule, like any other.
      // A bot closes its own ledger tasks (`auto_created`), so those need no watch.
      if (task.auto_created === 0 && carryingScheduleCount(task.id, nowIso) === 0) {
        patch.state = "waiting";
        patch.next_at = iso(nowMs + cooldownMs);
        patch.deadline_at = null;
      }
    }
    saveCheck(task.id, patch);
  }

  function noAnswer(candidate: Candidate, nowMs: number): void {
    const attempts = (candidate.check?.attempts ?? 0) + 1;
    const isOpenCheck = candidate.why === "schedule_ended" || candidate.why === "overdue_open" || candidate.why === "priority_checkin";
    if (attempts < MAX_ATTEMPTS) {
      const wait = Math.min(RETRY_BASE_MS, Math.max(settings.intervalMs, 1)) * 2 ** (attempts - 1);
      saveCheck(candidate.task.id, {
        attempts, next_at: iso(nowMs + wait),
        ...(isOpenCheck ? {} : { seen_at: candidate.check?.seen_at ?? "" }),
      });
      return;
    }
    if (candidate.why === "schedule_ended" || candidate.why === "overdue_open") {
      const escalatedFor = candidate.overdue.wakeLimited
        ? escalateOverdueOnce(candidate, "")
        : (candidate.overdue.anchorAt ?? candidate.check?.escalated_for ?? "");
      toReview(candidate.task, candidate.overdue.wakeLimited ? "일정 깨우기 한도 도달 후 미완료 상태" : null);
      saveCheck(candidate.task.id, {
        state: "idle", attempts: 0, deadline_at: null, checked_at: iso(nowMs),
        followup_count: maxFollowupsCap(), last_followup_at: iso(nowMs), escalated_for: escalatedFor,
      });
    } else if (candidate.why === "priority_checkin") {
      saveCheck(candidate.task.id, {
        state: "waiting", attempts: 0, deadline_at: null, checked_at: iso(nowMs),
        followup_count: (candidate.check?.followup_count ?? 0) + 1,
        last_followup_at: iso(nowMs),
        next_at: iso(nowMs + openCooldownFor(candidate.task.priority)),
      });
    } else {
      saveCheck(candidate.task.id, { attempts: 0, seen_at: candidate.newest, checked_at: iso(nowMs) });
    }
  }

  function parseResults(raw: unknown[]): Map<number, Answer> {
    const out = new Map<number, Answer>();
    const line = (value: unknown, max: number) => deps.redact(clip(typeof value === "string" ? value : "", max));
    for (const item of raw) {
      if (!item || typeof item !== "object") continue;
      const row = item as Record<string, unknown>;
      const { verdict } = row;
      if (typeof row.task_id !== "number" || (verdict !== "working" && verdict !== "finished" && verdict !== "unclear")) continue;
      const reason = line(row.reason, REASON_MAX);
      const rawAsk = row.ask && typeof row.ask === "object" ? row.ask as Record<string, unknown> : null;
      const question = line(rawAsk?.question, QUESTION_MAX);
      out.set(row.task_id, {
        // A status change must say why.
        verdict: reason ? verdict : "unclear",
        reason,
        // Only a plain yes counts. An engine that does not send it changes nothing.
        clean: row.clean === true,
        ask: typeof rawAsk?.bot_id === "string" && question ? { bot_id: rawAsk.bot_id.trim(), question } : null,
      });
    }
    return out;
  }

  /** The LLM was disconnected before it could answer: do what a hub without one does. */
  function releaseWithoutHubBot(): void {
    // Work already judged as going on (`waiting` without a deadline) stays watched until the LLM is back.
    const nowIso = iso(Date.now());
    const due = db.query(
      "SELECT task_id FROM task_status_checks WHERE state = 'due' OR (state = 'waiting' AND deadline_at IS NOT NULL)",
    ).all() as Array<{ task_id: number }>;
    for (const { task_id: id } of due) {
      const task = getTask(id);
      const open = task !== null && (task.status === "queued" || task.status === "in_progress") && carryingScheduleCount(id, nowIso) === 0;
      if (!open || toReview(task, null)) saveCheck(id, { state: "idle", deadline_at: null, attempts: 0 });
    }
  }

  /**
   * Open tasks with no carrying schedules left that nobody is watching:
   *  1) Past-due `done` or wake-limited (`max_wakeups_reached`) schedules that
   *     haven't been checked/escalated yet become `due` for bounded follow-up.
   *  2) Early-closed schedules, high/urgent active tasks, or past `due_at`
   *     tasks enter `waiting` so new reports or bounded cadence checks catch them.
   */
  function adoptUnwatched(now: string): void {
    db.run(
      `INSERT INTO task_status_checks (task_id, state, next_at, seen_at, checked_at, followup_count, last_followup_at)
       SELECT t.id, 'due', ?1, '', '', 0, '' FROM tasks t
         LEFT JOIN task_status_checks c ON c.task_id = t.id
        WHERE t.status IN ('queued', 'in_progress') AND t.auto_created = 0 AND (c.task_id IS NULL OR c.state = 'idle')
          AND NOT EXISTS (
            SELECT 1 FROM bot_schedules s
             WHERE s.task_id = t.id
               AND s.status IN ('pending', 'hold', 'deferred')
               AND NOT (s.status = 'pending' AND s.scheduled_at <= ?1 AND COALESCE(s.last_wakeup_skip_reason, '') = 'max_wakeups_reached')
          )
          AND NOT EXISTS (SELECT 1 FROM bot_schedule_series r WHERE r.task_id = t.id AND r.active = 1)
          AND (
            EXISTS (SELECT 1 FROM bot_schedules s WHERE s.task_id = t.id AND s.status = 'done' AND s.scheduled_at <= ?1)
            OR EXISTS (
              SELECT 1 FROM bot_schedules s
               WHERE s.task_id = t.id AND s.status = 'pending' AND s.scheduled_at <= ?1
                 AND COALESCE(s.last_wakeup_skip_reason, '') = 'max_wakeups_reached'
            )
          )
          AND COALESCE(c.escalated_for, '') != COALESCE(
            (SELECT MAX(s.scheduled_at) FROM bot_schedules s
              WHERE s.task_id = t.id AND s.scheduled_at <= ?1
                AND (s.status = 'done' OR (s.status = 'pending' AND COALESCE(s.last_wakeup_skip_reason, '') = 'max_wakeups_reached'))),
            ''
          )
       ON CONFLICT(task_id) DO UPDATE SET state = 'due', next_at = excluded.next_at,
         deadline_at = NULL, attempts = 0, asked_json = '[]', followup_count = 0, last_followup_at = ''`,
      [now],
    );
    db.run(
      `INSERT INTO task_status_checks (task_id, state, next_at, seen_at, checked_at)
       SELECT t.id, 'waiting', ?1, ?1, COALESCE(t.updated_at, t.created_at, ?1) FROM tasks t
         LEFT JOIN task_status_checks c ON c.task_id = t.id
        WHERE t.status IN ('queued', 'in_progress') AND t.auto_created = 0 AND (c.task_id IS NULL OR c.state = 'idle')
          AND NOT EXISTS (
            SELECT 1 FROM bot_schedules s
             WHERE s.task_id = t.id
               AND s.status IN ('pending', 'hold', 'deferred')
               AND NOT (s.status = 'pending' AND s.scheduled_at <= ?1 AND COALESCE(s.last_wakeup_skip_reason, '') = 'max_wakeups_reached')
          )
          AND NOT EXISTS (SELECT 1 FROM bot_schedule_series r WHERE r.task_id = t.id AND r.active = 1)
          AND (
            EXISTS (SELECT 1 FROM bot_schedules s WHERE s.task_id = t.id)
            OR LOWER(COALESCE(t.priority, 'normal')) IN ('high', 'urgent')
            OR (t.due_at IS NOT NULL AND t.due_at <= ?1)
          )
       ON CONFLICT(task_id) DO UPDATE SET state = 'waiting', next_at = excluded.next_at,
         seen_at = MAX(task_status_checks.seen_at, excluded.seen_at),
         checked_at = CASE WHEN task_status_checks.checked_at = '' THEN excluded.checked_at ELSE task_status_checks.checked_at END,
         deadline_at = NULL, attempts = 0, asked_json = '[]'`,
      [now],
    );
  }

  /** One look. Safe to call at any time; overlapping calls return at once. */
  async function sweep(): Promise<{ checked: number }> {
    if (running || settings.intervalMs <= 0) return { checked: 0 };
    if (!deps.isReady()) {
      releaseWithoutHubBot();
      return { checked: 0 };
    }
    running = true;
    try {
      const candidates = collect(Date.now());
      if (!candidates.length) return { checked: 0 };
      const raw = await deps.askHubBot(candidates.map((candidate) => evidence(candidate, Date.now()))).catch(() => null);
      const results = raw ? parseResults(raw) : new Map<number, Answer>();
      for (const candidate of candidates) {
        const answer = results.get(candidate.task.id);
        // The task moved while HubBot was thinking: the next look decides.
        if (Number(getTask(candidate.task.id)?.version) !== Number(candidate.task.version)) continue;
        if (answer) apply(candidate, answer, Date.now());
        else noAnswer(candidate, Date.now());
      }
      return { checked: candidates.length };
    } finally {
      running = false;
    }
  }

  function start(): void {
    if (timer || settings.intervalMs <= 0) return;
    timer = setInterval(() => {
      void sweep().catch((error) => console.warn(`[task-status-check] ${error instanceof Error ? error.message : String(error)}`));
    }, settings.intervalMs);
    timer.unref?.();
  }

  function stop(): void {
    if (timer) clearInterval(timer);
    timer = null;
  }

  /** True while the last schedule of this task ended and HubBot has not answered yet. */
  function isPending(taskId: number): boolean {
    return getCheck(taskId)?.state === "due";
  }

  return { enabled, isPending, isQuestion, openScheduleCount, request, sweep, start, stop };
}
