// Corrections: what HubBot puts right by itself, and whether it stayed right.
//
// The organization review finds that something is wrong. For the few things that
// are only records among the owner's own bots (a status, a slot, an assignee, a
// connection) there is nothing to ask: HubBot corrects them. This module holds
// what may be corrected, does it through the broker, keeps what stood before,
// and looks again later by plain code, without an LLM.
//
//   offers  The code says which corrections are possible for a task right now.
//           HubBot picks one of these or none. It can never name another.
//   run     Carries one out, within limits, and writes it down.
//   check   Looks twice: soon after, and once more later. A correction that a
//           person took back is never made again. One that did not work goes
//           back to the review, which then tries another way or asks.
//
// Nothing here finishes a task that a person made, deletes anything, restarts a
// bot, or writes to a bot at an outside provider.

import type { Database } from "bun:sqlite";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

const MAX_PER_DAY = 30;
/** Moving work is the heaviest correction: the new owner starts on it. */
const MAX_MOVES_PER_DAY = 4;
const FIRST_CHECK_MS = 30 * MINUTE_MS;
const LAST_CHECK_MS = DAY_MS;
/** A new owner, or a bot that was reconnected, gets this long to say something. */
const ANSWER_MS = 3 * HOUR_MS;
/** After its time came, a booked slot gets this long to show a result. */
const SLOT_ANSWER_MS = 3 * HOUR_MS;
const RECONNECT_AGAIN_MS = DAY_MS;
const WAKE_REACH_MS = 20 * HOUR_MS;

export type CorrectionAct = "close_task" | "resume_slot" | "book_check" | "reassign" | "reconnect";
export const CORRECTION_ACTS: readonly CorrectionAct[] = ["close_task", "resume_slot", "book_check", "reassign", "reconnect"];
export const CORRECTION_LABEL: Record<CorrectionAct, string> = {
  close_task: "끝난 업무 정리", resume_slot: "보류한 일정 다시 시작", book_check: "빠진 다음 일정 등록", reassign: "담당 바꾸기", reconnect: "봇 다시 연결",
};

/** One correction the code offers. `words`: only a quote from these counts as grounds. */
export interface CorrectionOffer {
  act: CorrectionAct;
  taskId: number;
  slotId?: number;
  botId?: string;
  /** With several owners HubBot says whose step it is (`book_check`). */
  owners?: string[];
  /** Whose share is handed over (`reassign`). Every owner when missing. */
  fromIds?: string[];
  what: string;
  words?: string[];
}

export interface CorrectionPlan {
  offer: CorrectionOffer;
  /** Who takes over (`reassign`). */
  botId: string;
  /** When a slot should run (`resume_slot`, `book_check`). */
  at: string;
  message: string;
  quote: string;
  reason: string;
}

export interface CorrectionBot { id: string; name: string; online: boolean; muted: boolean; working: boolean; outside: boolean }

export interface OrgCorrectionsDeps {
  db: Database;
  /** True only while the person lets HubBot act without asking. */
  mayAct: () => boolean;
  listBots: () => CorrectionBot[];
  isHuman: (id: string) => boolean;
  peerLabel: (id: string) => string;
  /** `done` also closes the slots whose time has passed. `review` leaves every slot as it is. */
  closeTask: (taskId: number, status: "done" | "review", note: string) => boolean;
  setSlot: (slotId: number, patch: { status: "pending"; scheduled_at: string; note: string }, onBeforeCommit?: () => void) => boolean;
  /** The id of the new slot, or null. */
  bookSlot: (slot: { taskId: number; botId: string; at: string; title: string; why: string }) => number | null;
  /** Hands the share of `fromIds` in one task, with their open slots, to another bot. */
  moveTask: (taskId: number, fromIds: string[], toId: string, note: string) => boolean;
  /** Asks the bridge to connect again. Never a restart. */
  reconnect: (botId: string) => boolean;
  sendToBot: (botId: string, text: string) => number | null;
  hubBotId: string;
}

export type CorrectionState = "watching" | "held" | "undone" | "failed";

export interface CorrectionRow {
  id: number;
  case_key: string;
  act: CorrectionAct;
  task_id: number;
  slot_id: number | null;
  bot_id: string;
  title: string;
  before_json: string;
  quote: string;
  reason: string;
  at: string;
  state: CorrectionState;
  check_at: string;
  checked_at: string;
  outcome: string;
  /** 1 when a person took it back. It is not made again. */
  by_person: number;
}

type TaskRow = { id: number; title: string; status: string; assignees_json: string; auto_created: number | null; status_changed_by: string | null };
type SlotRow = { id: number; bot_id: string; status: string; scheduled_at: string; updated_at: string; updated_by: string | null; last_wakeup_reply_message_id: number | null };

const iso = (ms: number): string => new Date(ms).toISOString();

function idList(raw: string | null | undefined): string[] {
  try {
    const parsed = JSON.parse(raw || "[]");
    return Array.isArray(parsed) ? parsed.map(String).filter(Boolean) : [];
  } catch {
    return [];
  }
}

export function ensureOrgCorrectionsSchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS org_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_key TEXT NOT NULL,
    act TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    slot_id INTEGER,
    bot_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    before_json TEXT NOT NULL DEFAULT '{}',
    quote TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'watching',
    check_at TEXT NOT NULL,
    checked_at TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '',
    by_person INTEGER NOT NULL DEFAULT 0
  )`);
  db.run("CREATE INDEX IF NOT EXISTS idx_org_corrections_task ON org_corrections(task_id, id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_org_corrections_state ON org_corrections(state, check_at)");
}

export function createOrgCorrections(deps: OrgCorrectionsDeps) {
  const { db } = deps;

  const getTask = (id: number) => db.query("SELECT id, title, status, assignees_json, auto_created, status_changed_by FROM tasks WHERE id = ?").get(id) as TaskRow | null;
  const getSlot = (id: number) => db.query("SELECT id, bot_id, status, scheduled_at, updated_at, updated_by, last_wakeup_reply_message_id FROM bot_schedules WHERE id = ?").get(id) as SlotRow | null;

  function beforeOf(row: CorrectionRow): Record<string, unknown> {
    try {
      return JSON.parse(row.before_json) as Record<string, unknown>;
    } catch {
      return {};
    }
  }

  /** What was tried on this task before, newest last. */
  function history(taskId: number): CorrectionRow[] {
    return (db.query("SELECT * FROM org_corrections WHERE task_id = ? ORDER BY id DESC LIMIT 6").all(taskId) as CorrectionRow[]).reverse();
  }

  /** A correction a person took back stays off for good; one that did not work is not repeated for a week. */
  function spent(offer: Pick<CorrectionOffer, "act" | "taskId">, nowMs: number): boolean {
    return db.query("SELECT 1 FROM org_corrections WHERE task_id = ? AND act = ? AND (by_person = 1 OR state = 'watching' OR (state IN ('failed', 'undone') AND at > ?)) LIMIT 1")
      .get(offer.taskId, offer.act, iso(nowMs - 7 * DAY_MS)) !== null;
  }

  function reconnectedLately(botId: string, nowMs: number): boolean {
    return db.query("SELECT 1 FROM org_corrections WHERE act = 'reconnect' AND bot_id = ? AND at > ? LIMIT 1").get(botId, iso(nowMs - RECONNECT_AGAIN_MS)) !== null;
  }

  /** A reconnection of this bot, asked for on any task, whose outcome is still open. */
  function reconnecting(botId: string): boolean {
    return db.query("SELECT 1 FROM org_corrections WHERE act = 'reconnect' AND bot_id = ? AND state = 'watching' LIMIT 1").get(botId) !== null;
  }

  /** Keeps only what may be done now. Empty while the person wants to be asked each time. */
  function allowed(offers: CorrectionOffer[], nowMs: number): CorrectionOffer[] {
    if (!offers.length || !deps.mayAct()) return [];
    const count = (where: string) => Number((db.query(`SELECT COUNT(*) AS n FROM org_corrections WHERE at > ? ${where}`).get(iso(nowMs - DAY_MS)) as { n: number }).n);
    if (count("") >= MAX_PER_DAY) return [];
    const mayMove = count("AND act = 'reassign'") < MAX_MOVES_PER_DAY;
    return offers.filter((offer) => (offer.act !== "reassign" || mayMove) && !spent(offer, nowMs)
      && (offer.act !== "reconnect" || !reconnectedLately(offer.botId ?? "", nowMs)));
  }

  /** The bots that may take work over. */
  function successors(): CorrectionBot[] {
    return deps.listBots().filter((bot) => bot.online && !bot.muted && !bot.outside);
  }

  function run(caseKey: string, plan: CorrectionPlan, nowMs: number): boolean {
    const { offer } = plan;
    const task = getTask(offer.taskId);
    // The records may have moved while HubBot was reading.
    if (!task || task.status === "done" || !deps.mayAct() || spent(offer, nowMs)) return false;
    const owners = idList(task.assignees_json);
    const workers = owners.filter((id) => id !== deps.hubBotId);
    const slot = offer.slotId ? getSlot(offer.slotId) : null;
    const before: Record<string, unknown> = { status: task.status, assignees: owners };
    let slotId = offer.slotId ?? null;
    let botId = offer.botId ?? workers[0] ?? "";
    let check = nowMs + FIRST_CHECK_MS;
    let done = false;
    switch (offer.act) {
      case "close_task": {
        // Only the person finishes what the person made.
        const status = task.auto_created === 1 ? "done" as const : "review" as const;
        if (task.status === status) return false;
        before.to = status;
        done = deps.closeTask(task.id, status, `허브봇이 정리함: ${plan.reason} (근거: “${plan.quote}”)`);
        break;
      }
      case "resume_slot": {
        if (slot?.status !== "hold") return false;
        Object.assign(before, { slot_status: slot.status, slot_at: slot.scheduled_at });
        done = deps.setSlot(slot.id, { status: "pending", scheduled_at: plan.at, note: `허브봇이 보류를 풀었음: ${plan.reason}` });
        botId = slot.bot_id;
        break;
      }
      case "book_check": {
        if (!botId || !plan.message) return false;
        slotId = deps.bookSlot({ taskId: task.id, botId, at: plan.at, title: task.title, why: plan.message });
        done = slotId !== null;
        break;
      }
      case "reassign": {
        const next = successors().find((bot) => bot.id === plan.botId);
        const from = workers.filter((id) => offer.fromIds?.includes(id) ?? true);
        if (!next || from.includes(next.id) || (offer.fromIds && !from.length)) return false;
        before.from = from;
        done = deps.moveTask(task.id, from, next.id, `허브봇이 담당을 바꿈: ${plan.reason}`);
        if (!done) return false;
        botId = next.id;
        before.message_id = deps.sendToBot(next.id, plan.message);
        for (const old of from) {
          deps.sendToBot(old, `[담당 변경] 업무 #${task.id} “${task.title.slice(0, 80)}”은 답이 없어 ${deps.peerLabel(next.id)}에게 넘겼습니다. 해 둔 것이 있으면 이 메시지에 답글로 알려 주시고, 이어서 하지는 마세요.`);
        }
        check = nowMs + ANSWER_MS;
        break;
      }
      case "reconnect": {
        if (!botId) return false;
        done = deps.reconnect(botId);
        break;
      }
    }
    if (!done) return false;
    db.run(
      `INSERT INTO org_corrections (case_key, act, task_id, slot_id, bot_id, title, before_json, quote, reason, at, check_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [caseKey, offer.act, task.id, slotId, botId, task.title.slice(0, 140), JSON.stringify(before), plan.quote, plan.reason, iso(nowMs), iso(check)],
    );
    return true;
  }

  function spokeSince(botId: string, sinceIso: string): boolean {
    return db.query("SELECT 1 FROM messages WHERE from_id = ? AND sent_at > ? AND COALESCE(from_kind, '') != 'system' LIMIT 1").get(botId, sinceIso) !== null
      || db.query("SELECT 1 FROM shared_states WHERE bot_id = ? AND updated_at > ? LIMIT 1").get(botId, sinceIso) !== null;
  }

  /** Did a person write to this task or slot since then? */
  function personTouched(kind: "task" | "schedule", id: number, sinceIso: string): boolean {
    return (db.query("SELECT DISTINCT actor_id FROM activity_events WHERE object_key = ? AND created_at > ?").all(`${kind}:${id}`, sinceIso) as Array<{ actor_id: string | null }>)
      .some((row) => row.actor_id !== null && (row.actor_id === "dashboard" || deps.isHuman(row.actor_id)));
  }

  type Finding = { state: CorrectionState; outcome: string; byPerson?: boolean; again?: number; wake?: number };

  function look(row: CorrectionRow, nowMs: number): Finding {
    const task = getTask(row.task_id);
    const last = nowMs >= Date.parse(row.at) + LAST_CHECK_MS;
    const wait = (outcome: string, ms = LAST_CHECK_MS): Finding => ({ state: "watching", outcome, again: Math.max(nowMs + MINUTE_MS, Date.parse(row.at) + ms) });
    if (!task) return { state: "held", outcome: "업무가 없어져 더 볼 것이 없음" };
    const taken = (kind: "task" | "schedule", id: number, what: string): Finding => personTouched(kind, id, row.at)
      ? { state: "undone", outcome: `대표님이 ${what}`, byPerson: true } : { state: "undone", outcome: `다시 ${what}` };
    if (row.act === "close_task") {
      if (task.status === "done" || task.status === "review") return last ? { state: "held", outcome: "하루 뒤에도 그대로 끝난 상태임" } : wait("끝난 상태 그대로임");
      return taken("task", task.id, "열린 상태로 되돌림");
    }
    // Finished meanwhile: whatever was corrected did its part.
    if (task.status === "done" || task.status === "review") return { state: "held", outcome: "그 뒤 업무가 끝남" };
    if (row.act === "reassign") {
      if (!idList(task.assignees_json).includes(row.bot_id)) return taken("task", task.id, "담당을 바꿈");
      if (spokeSince(row.bot_id, row.at)) return { state: "held", outcome: "새 담당이 이어받아 답함" };
      return deps.listBots().some((bot) => bot.id === row.bot_id && bot.working) && !last
        ? wait("새 담당이 일하는 중임", nowMs - Date.parse(row.at) + HOUR_MS) : { state: "failed", outcome: "새 담당도 답이 없음" };
    }
    if (row.act === "reconnect") {
      const missed = row.slot_id ? getSlot(row.slot_id) : null;
      if (missed) {
        // It is about the step it slept through: other words do not settle that.
        if (missed.status !== "pending" || missed.bot_id !== row.bot_id) return { state: "held", outcome: "놓친 일정이 다시 움직임" };
        if (missed.last_wakeup_reply_message_id) return { state: "held", outcome: "놓친 일정에 답이 옴" };
        const woken = Date.parse(String(beforeOf(row).woken_again ?? ""));
        if (woken) {
          return nowMs < woken + SLOT_ANSWER_MS ? { state: "watching", outcome: "다시 연결되어 놓친 일정을 다시 깨움", again: woken + SLOT_ANSWER_MS }
            : { state: "failed", outcome: "다시 연결됐지만 놓친 일정은 그대로임" };
        }
        if (spokeSince(row.bot_id, row.at)) return { state: "watching", outcome: "다시 연결되어 놓친 일정을 다시 깨움", wake: missed.id, again: nowMs + SLOT_ANSWER_MS };
      }
      if (spokeSince(row.bot_id, row.at)) return { state: "held", outcome: "다시 연결된 뒤 답이 옴" };
      return nowMs < Date.parse(row.at) + 2 * HOUR_MS ? wait("다시 연결을 청했고 아직 말이 없음", 2 * HOUR_MS) : { state: "failed", outcome: "다시 연결해도 답이 없음" };
    }
    const slot = row.slot_id ? getSlot(row.slot_id) : null;
    if (!slot) return { state: "undone", outcome: "일정이 없어짐", byPerson: true };
    if (slot.status === "done") return { state: "held", outcome: "그 일정이 끝남" };
    if (slot.status === "hold") return taken("schedule", slot.id, "보류로 돌림");
    const at = Date.parse(slot.scheduled_at);
    if (spokeSince(slot.bot_id, iso(at))) return { state: "held", outcome: "그때 담당이 이어서 답함" };
    if (nowMs < at + SLOT_ANSWER_MS) return { state: "watching", outcome: "일정이 잡혀 있음", again: at + SLOT_ANSWER_MS };
    return { state: "failed", outcome: "시각이 지났는데 담당의 답이 없음" };
  }

  /** Nobody calls a bot again for a step whose wake-ups are used up. Once it speaks, it gets a full count of them. */
  function wakeAgainSlot(slotId: number, nowMs: number, onBeforeCommit?: () => void): boolean {
    const slot = getSlot(slotId);
    if (!slot || !deps.mayAct()) return false;
    // The wake-up only looks a day back.
    const at = Date.parse(slot.scheduled_at) > nowMs - WAKE_REACH_MS ? slot.scheduled_at : iso(nowMs);
    return deps.setSlot(slotId, { status: "pending", scheduled_at: at, note: "담당이 다시 연결되어 허브봇이 놓친 일정을 다시 깨움" }, onBeforeCommit);
  }

  function writeCorrection(next: CorrectionRow): void {
    db.run(
      "UPDATE org_corrections SET before_json = ?, state = ?, outcome = ?, by_person = ?, checked_at = ?, check_at = ? WHERE id = ?",
      [next.before_json, next.state, next.outcome, next.by_person, next.checked_at, next.check_at, next.id],
    );
  }

  /** Looks at every correction that is due. Costs no LLM call. Returns those that are settled now. */
  function check(nowMs: number): CorrectionRow[] {
    const settled: CorrectionRow[] = [];
    for (const row of db.query("SELECT * FROM org_corrections WHERE state = 'watching' AND check_at <= ? ORDER BY id LIMIT 40").all(iso(nowMs)) as CorrectionRow[]) {
      const found = look(row, nowMs);
      let state = found.state;
      let outcome = found.outcome;
      let again = found.again;
      let beforeJson = row.before_json;
      let persisted = false;
      if (found.wake) {
        const wokenNext: CorrectionRow = {
          ...row,
          before_json: JSON.stringify({ ...beforeOf(row), woken_again: iso(nowMs) }),
          state,
          outcome,
          by_person: found.byPerson ? 1 : 0,
          checked_at: iso(nowMs),
          check_at: state === "watching" ? iso(again ?? nowMs + HOUR_MS) : row.check_at,
        };
        let wroteInTx = false;
        // Pass the org_corrections write into setSlot's SQLite transaction so bot_schedules re-arm
        // and woken_again commit/rollback atomically, before any post-commit SSE emission.
        const ok = wakeAgainSlot(found.wake, nowMs, () => {
          writeCorrection(wokenNext);
          wroteInTx = true;
        });
        if (ok) {
          beforeJson = wokenNext.before_json;
          if (wroteInTx) persisted = true;
        } else {
          // Keep watching without claiming a wake-up when autonomy is off, slot update failed,
          // or the combined transaction rolled back before commit.
          state = "watching";
          outcome = "다시 연결됐으나 놓친 일정을 아직 깨우지 못함";
          again = nowMs + HOUR_MS;
        }
      }
      const next: CorrectionRow = {
        ...row, before_json: beforeJson, state, outcome, by_person: found.byPerson ? 1 : 0, checked_at: iso(nowMs),
        check_at: state === "watching" ? iso(again ?? nowMs + HOUR_MS) : row.check_at,
      };
      if (!persisted) writeCorrection(next);
      if (next.state !== "watching") settled.push(next);
    }
    return settled;
  }

  function since(sinceIso: string): CorrectionRow[] {
    return db.query("SELECT * FROM org_corrections WHERE at > ?1 OR checked_at > ?1 ORDER BY id DESC LIMIT 60").all(sinceIso) as CorrectionRow[];
  }

  return { allowed, run, check, reconnecting, history, since, successors };
}

export type OrgCorrections = ReturnType<typeof createOrgCorrections>;
