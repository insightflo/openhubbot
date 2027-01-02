// Cases that HubBot looks into for itself.
//
// The organization review (`org_review`) shows HubBot what plain code found
// suspicious, once, without tools. Two things go wrong there: it misreads a
// scrap of the records, and it never sees what the code did not flag. This
// module gives it both:
//
//   board        Everything that is open, one line each. HubBot picks a few rows
//                that the review does not see.
//   investigate  One case, read with tools that only read, until HubBot can say
//                what is wrong and which words show it.
//   notes        What it looked at, what is still open, when it is done, when to
//                look again. The next look at the same case starts from there.
//
// Nothing is changed from here. The review takes a conclusion through the same
// checks and the same acts as its own (`org_corrections`).
//
//   mode "record"  Conclusions are only written down, next to what the review did.
//   mode "act"     The review follows the conclusion instead of its first guess.
//   mode "off"     None of this happens.
//
// A day has a limit on cases and on tokens, the review's own included. Above it
// the review goes on alone, as without this module. The last part of it is kept
// for work that nobody is on, so that busy days do not leave that unread.

import type { Database } from "bun:sqlite";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;
/** One tool answer. Longer ones are cut, and say so. */
const TOOL_CHARS = 7_000;
const MAX_ROUNDS = 8;
/** How often a conclusion that cannot be used is sent back within one talk. */
const MAX_FIXES = 2;
const MAX_CALLS_PER_ROUND = 4;
/** One case never holds up the review for longer than this. */
const MAX_CASE_MS = 6 * MINUTE_MS;
/** The last answer gets at least this long. */
const CONCLUDE_MS = 2 * MINUTE_MS;
export const MAX_PICKS = 4;
/** After an answer that was cut off or unusable, fewer rows are asked for. */
const RETRY_PICKS = 2;
/** Rows of the board may use at most this share of a day's cases. */
const BOARD_SHARE = 0.4;
/** Everything but work that nobody is on stops here. */
const ORDINARY_SHARE = 0.8;
/** A case whose reading broke off waits longer each time: one hour, four, sixteen. */
const BROKEN_BASE_MS = HOUR_MS;
const MAX_BROKEN = 3;
/** A picked row that has not moved is not read again for this long. */
const SAME_ROW_MS = DAY_MS;

export type OrgCasesMode = "off" | "record" | "act";
export type CaseSource = "review" | "follow" | "board";
/** The `company_*` steps belong to `broker/company.ts`, which reads with the same tools. */
export type CaseStep = "pick" | "read" | "conclude" | "company_measure" | "company_finished" | "company_judge_read" | "company_judge" | "company_plan_read" | "company_plan";
export type ToolCall = { id: string; name: string; arguments: Record<string, unknown> };
export type Round = { ok: boolean; text: string; toolCalls: ToolCall[]; input: number; cached: number; output: number; error?: string | null };
export type Message = { role: "user" | "assistant" | "tool"; content: string; tool_calls?: ToolCall[]; tool_results?: Array<{ call_id: string; tool_name: string; content: string; is_error: boolean }> };
export interface CaseBot { id: string; name: string; does: string; online: boolean; muted: boolean; outside: boolean; /** The computer it runs on. */ runsOn?: string }
export interface OrgCasesDeps {
  db: Database;
  /** Null when no answer came within `timeoutMs`. */
  ask: (step: CaseStep, messages: Message[], timeoutMs: number) => Promise<Round | null>;
  listBots: () => CaseBot[];
  isHuman: (id: string) => boolean;
  peerLabel: (id: string) => string;
  /** Progress fillers and relayed cards that are nobody's own words. */
  isNoise: (fromId: string, text: string) => boolean;
  redact: (text: string) => string;
  timeZone: () => string;
  hubBotId: string;
  /** What this task is for, when it belongs to a goal. "" otherwise. */
  goalOf?: (taskId: number) => string;
  settings: { mode: OrgCasesMode; casesPerDay: number; tokensPerDay: number; pickGapMs: number };
}

export type Conclusion = {
  verdict: "fine" | "waiting" | "problem";
  act: string;
  cause: string;
  bot_id: string;
  message: string;
  in_hours: number | null;
  done_when: string;
  check_after_hours: number | null;
  summary: string;
  checked: string;
  missing: string;
  /** Null when HubBot did not say what the work takes. "" when it takes nothing special. */
  needs: string | null;
  /** Only quotes that stand in what was read. */
  evidence: Evidence[];
};

/** A quote with the record it stands in, as the code found it. `at` is "" when that record has no time. */
export type Evidence = { ref: string; quote: string; at: string };

export interface CaseAsk {
  key: string;
  source: CaseSource;
  /** What to find out, and what is known so far. */
  what: string;
  /** What plain code saw. Grounds like any record, unlike HubBot's own guesses. */
  seen?: string[];
  /** Corrections the code offers right now, in words. */
  canFix?: string[];
  /** Records for a kind of case that has no reader here. */
  records?: string;
  /** What was concluded about other cases in the same look. */
  others?: string[];
}

export interface CaseFinding {
  key: string;
  conclusion: Conclusion | null;
  /** The bots HubBot really read, by id. */
  botsRead: Set<string>;
  rounds: number;
  input: number;
  cached: number;
  output: number;
  seconds: number;
  error?: string;
}

/** How a talk ended. `args` is what it concluded, or null when it did not. */
export interface TalkResult {
  args: Record<string, unknown> | null;
  /** The bots HubBot really read, by id. */
  botsRead: Set<string>;
  rounds: number;
  input: number;
  cached: number;
  output: number;
  seconds: number;
  error?: string;
}

/** One look at one case. The newest row of a key is the case's file. */
export interface CaseNote {
  id: number;
  at: string;
  key: string;
  title: string;
  source: CaseSource;
  mode: OrgCasesMode;
  /** What the review alone made of it. */
  first_verdict: string;
  first_act: string;
  first_summary: string;
  verdict: string;
  act: string;
  bot_id: string;
  cause: string;
  summary: string;
  message: string;
  done_when: string;
  checked: string;
  missing: string;
  evidence_json: string;
  /** What the code made of the conclusion, and why. */
  final_verdict: string;
  final_act: string;
  guard: string;
  /** The board's line at the time, to see whether the row moved since. */
  line: string;
  next_at: string;
  rounds: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  seconds: number;
  error: string;
}

type Row = Record<string, any>;

const iso = (ms: number) => new Date(ms).toISOString();
const list = (raw: unknown): any[] => { try { const value = JSON.parse(String(raw || "[]")); return Array.isArray(value) ? value : []; } catch { return []; } };
const flat = (value: string) => value.replace(/\s+/g, " ").trim();

const NOTE_COLUMNS = [
  "at", "key", "title", "source", "mode", "first_verdict", "first_act", "first_summary", "verdict", "act", "bot_id", "cause", "summary", "message", "done_when",
  "checked", "missing", "evidence_json", "final_verdict", "final_act", "guard", "line", "next_at", "rounds", "input_tokens", "cached_tokens", "output_tokens", "seconds", "error",
] as const satisfies ReadonlyArray<keyof CaseNote>;

export function ensureOrgCasesSchema(db: Database): void {
  const numbers = new Set(["rounds", "input_tokens", "cached_tokens", "output_tokens", "seconds"]);
  db.run(`CREATE TABLE IF NOT EXISTS org_case_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ${NOTE_COLUMNS.map((name) => numbers.has(name) ? `${name} INTEGER NOT NULL DEFAULT 0` : `${name} TEXT NOT NULL DEFAULT ''`).join(",\n    ")}
  )`);
  db.run("CREATE INDEX IF NOT EXISTS idx_org_case_notes_key ON org_case_notes(key, id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_org_case_notes_at ON org_case_notes(at)");
}

/** One line of what was read, and when it was written. */
export type ReadLine = { text: string; at: string };

/**
 * Keeps the evidence that really stands in one of these lines, and takes the
 * record and its time from that line, never from the answer. A quote is one
 * unbroken piece. Of one joined with an ellipsis only a long piece counts:
 * what was left out may have said the opposite.
 */
export function groundedEvidence(evidence: unknown, lines: ReadLine[]): Evidence[] {
  const plain = (value: string) => flat(value.replace(/["“”‘’'`*]/g, ""));
  const read = lines.map((line) => ({ ...line, plain: plain(line.text) }));
  if (!Array.isArray(evidence)) return [];
  return evidence.flatMap((row): Evidence[] => {
    if (!row || typeof row !== "object") return [];
    const { ref, quote } = row as Record<string, unknown>;
    const words = flat(typeof quote === "string" ? quote : "");
    const parts = words.split(/\s*(?:…|\.{3,})\s*/).filter(Boolean).sort((a, b) => b.length - a.length);
    const piece = [words, ...(parts.length > 1 ? parts.slice(0, 1).filter((part) => part.length >= 10) : [])]
      .find((part) => plain(part).length >= 4 && read.some((line) => line.plain.includes(plain(part))));
    if (piece === undefined) return [];
    const found = read.filter((line) => line.plain.includes(plain(piece)));
    const named = typeof ref === "string" ? flat(ref) : "";
    // The same words may stand in several records. The one that was named counts if they do stand there.
    const line = found.find((one) => named && one.plain.startsWith(`${named} `)) ?? found[0]!;
    return [{ ref: /^[a-z]+:\S+/u.exec(line.plain)?.[0] ?? "", quote: piece.slice(0, 200), at: line.at }];
  });
}

export function createOrgCases(deps: OrgCasesDeps) {
  const { db, settings } = deps;
  const clip = (value: unknown, max: number) => { const line = flat(deps.redact(String(value ?? ""))); return line.length <= max ? line : `${line.slice(0, max - 1)}…`; };
  const ends = (value: unknown, head: number, tail: number) => { const line = flat(deps.redact(String(value ?? ""))); return line.length <= head + tail ? line : `${line.slice(0, head)} … ${line.slice(-tail)}`; };
  const who = (id: string | null) => !id ? "" : deps.isHuman(id) ? "대표님" : id === deps.hubBotId ? "허브봇" : deps.peerLabel(id);
  function at(value: string | number | null): string {
    const ms = typeof value === "number" ? value : Date.parse(value ?? "");
    if (!Number.isFinite(ms)) return "";
    // "sv-SE" writes ISO order only with the year in it. Another year than this one is always shown.
    return new Intl.DateTimeFormat("sv-SE", { timeZone: deps.timeZone(), year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(ms)).replace(new RegExp(`^${new Date(Date.now()).getUTCFullYear()}-`), "");
  }
  const all = (sql: string, ...args: any[]) => db.query(sql).all(...args) as Row[];
  const one = (sql: string, ...args: any[]) => db.query(sql).get(...args) as Row | null;
  /**
   * When each line was written. Filled while a case is read, so that a quote can
   * be dated. HubBot's own words get no date: they never show that a fix worked.
   */
  let stamps: Map<string, string> | null = null;
  const stamped = (line: string, by: string | null | undefined, when: string | null | undefined) => { if (when && by !== deps.hubBotId) stamps?.set(flat(line), when); return line; };
  const table = (name: string) => one("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", name) !== null;
  const NOT_SYSTEM = "COALESCE(from_kind, '') != 'system'";

  /** When a bot last said anything to anybody. */
  function lastHeard(botId: string): string {
    return [one(`SELECT MAX(sent_at) AS at FROM messages WHERE from_id = ? AND ${NOT_SYSTEM}`, botId)?.at, one("SELECT MAX(updated_at) AS at FROM shared_states WHERE bot_id = ?", botId)?.at]
      .filter(Boolean).sort().at(-1) ?? "";
  }
  const unanswered = (botId: string) => all("SELECT id, sent_at, text FROM messages WHERE from_id = ? AND to_id = ? AND sent_at > ? AND sent_at > ? ORDER BY id LIMIT 10",
    deps.hubBotId, botId, lastHeard(botId), iso(Date.now() - 14 * DAY_MS)).filter((row) => String(row.text ?? "").trim() && !deps.isNoise(deps.hubBotId, row.text));
  /** Silent for over an hour. A bot that was only just written to is not. */
  const silent = (rows: Row[]) => rows.length > 0 && rows[0]!.sent_at < iso(Date.now() - HOUR_MS);

  function slotLine(slot: Row): string {
    const woken = slot.wakeup_count > 0 ? `, ${slot.wakeup_count}번 깨움${slot.last_wakeup_reply_message_id ? "(답함)" : "(답 없음)"}` : "";
    const past = slot.status !== "done" && slot.scheduled_at < iso(Date.now()) ? ", 때가 지남" : "";
    return `slot:${slot.id} ${at(slot.scheduled_at)} ${slot.status}${past}${woken} ${clip(slot.title, 50)}`;
  }

  function openTasksOf(): Map<string, number> {
    const load = new Map<string, number>();
    for (const task of all("SELECT assignees_json FROM tasks WHERE status IN ('queued', 'in_progress')")) for (const id of list(task.assignees_json).map(String)) load.set(id, (load.get(id) ?? 0) + 1);
    return load;
  }

  function botLines(load = openTasksOf()): string[] {
    return deps.listBots().filter((bot) => !bot.muted).map((bot) => {
      const waiting = unanswered(bot.id);
      return `${bot.id} ${bot.name} | ${bot.online ? "연결됨" : "끊김"} | 업무 ${load.get(bot.id) ?? 0}건 | 마지막 말 ${at(lastHeard(bot.id)) || "없음"}${silent(waiting) ? ` | 허브봇 글 ${waiting.length}통에 답 없음(${at(waiting[0]!.sent_at)}부터)` : ""} | ${clip(bot.does, 50)}`;
    });
  }

  /** Everything that is open, one line each. Nothing is left out for looking fine. */
  function board(): { now: string; bots: string[]; lines: Array<{ key: string; line: string }> } {
    const nowMs = Date.now();
    const now = iso(nowMs);
    const bots = new Map(deps.listBots().map((bot) => [bot.id, bot]));
    const quiet = new Map([...bots.keys()].map((id) => [id, unanswered(id)]));
    const lines: Array<{ key: string; line: string }> = [];
    const slots = all("SELECT * FROM bot_schedules WHERE task_id IS NOT NULL AND status != 'done' ORDER BY scheduled_at");
    const series = new Set(all("SELECT DISTINCT task_id FROM bot_schedule_series WHERE active = 1 AND task_id IS NOT NULL").map((row) => row.task_id));
    const load = openTasksOf();
    for (const task of all("SELECT * FROM tasks WHERE status IN ('queued', 'in_progress') ORDER BY id")) {
      const owners = list(task.assignees_json).map(String);
      const said = (list(task.updates_json) as Row[]).filter((entry) => owners.includes(entry.by) && entry.kind !== "status" && entry.text).at(-1);
      const own = slots.filter((slot) => slot.task_id === task.id);
      lines.push({ key: `task:${task.id}`, line: [
        clip(task.title, 70), `담당 ${owners.map((id) => { const bot = bots.get(id); return `${who(id)}${id === deps.hubBotId || bot?.online ? "" : "(끊김)"}${silent(quiet.get(id) ?? []) ? "(답 없음)" : ""}`; }).join(", ") || "없음"}`,
        `만든 때 ${at(task.created_at)}`, task.due_at ? `기한 ${at(task.due_at)}${task.due_at < now ? "(지남)" : ""}` : "",
        own.length ? own.slice(0, 3).map(slotLine).join("; ") + (own.length > 3 ? ` 외 ${own.length - 3}개` : "") : "일정 없음", series.has(task.id) ? "되풀이 일정 있음" : "",
        said ? `담당의 마지막 말 ${at(said.at)}: ${ends(said.text, 60, 60)}` : "담당이 이 업무에 남긴 말 없음",
      ].filter(Boolean).join(" | ") });
    }
    for (const row of all("SELECT * FROM human_approvals WHERE (status = 'pending' AND created_at > ?) OR (status = 'approved' AND decided_at > ? AND decided_at < ? AND vault_lease_meta_json IS NULL) ORDER BY id",
      iso(nowMs - 5 * DAY_MS), iso(nowMs - 2 * DAY_MS), iso(nowMs - 45 * 60_000))) {
      lines.push({ key: `approval:${row.id}`, line: `${who(row.requester_id)}의 요청 “${clip(row.title, 80)}” | ${row.status === "pending" ? `${at(row.created_at)}부터 대표님 답을 기다림` : `${at(row.decided_at)} 승인${row.selected_option ? `: ${clip(row.selected_option, 60)}` : ""}. 실행됐는지는 안 적혀 있음`}` });
    }
    const hubRoom = `direct:${deps.hubBotId}`;
    for (const row of all(`SELECT m.* FROM messages m WHERE sent_at BETWEEN ? AND ? AND ${NOT_SYSTEM} AND room_id IS NOT NULL
        AND (from_id = 'dashboard' OR from_id IN (SELECT id FROM peers WHERE LOWER(COALESCE(role, '')) = 'human')) ORDER BY id DESC LIMIT 60`, iso(nowMs - DAY_MS), iso(nowMs - HOUR_MS)).reverse()) {
      if (flat(row.text ?? "").length < 6) continue;
      const after = one(`SELECT text, sent_at FROM messages WHERE room_id = ? AND id > ? AND from_id != ? AND ${NOT_SYSTEM} ORDER BY id LIMIT 1`, row.room_id, row.id, row.from_id);
      lines.push({ key: `request:${row.id}`, line: `${at(row.sent_at)} 대표님이 ${row.room_id === hubRoom ? "허브봇" : clip(who(String(row.room_id).replace(/^direct:/, "")), 30)}에게: ${clip(row.text, 100)} | ${after ? `첫 답 ${at(after.sent_at)}: ${clip(after.text, 60)}` : "답이 없음"}` });
    }
    for (const row of all("SELECT * FROM chat_rooms WHERE id LIKE 'grp:%' AND deleted = 0 AND COALESCE(status, 'active') = 'active'")) {
      const last = one(`SELECT * FROM messages WHERE room_id = ? AND ${NOT_SYSTEM} ORDER BY id DESC LIMIT 1`, row.id);
      if ((last?.sent_at ?? row.created_at) < iso(nowMs - 7 * DAY_MS)) continue;
      const tasks = Number(one("SELECT COUNT(*) AS n FROM tasks WHERE parent_room_id = ?1 OR room_id = ?1 OR source_room_id = ?1", row.id)!.n);
      lines.push({ key: `room:${row.id}`, line: `방 “${clip(row.name, 50)}” | 봇 ${list(row.members_json).filter((id) => bots.has(id)).map(who).join(", ") || "없음"} | 연결된 업무 ${tasks}건 | ${last ? `마지막 글 ${at(last.sent_at)} ${who(last.from_id)}: ${clip(last.text, 60)}` : "글 없음"}` });
    }
    for (const row of all("SELECT * FROM hub_open_incidents WHERE state = 'open' ORDER BY opened_at DESC LIMIT 15")) lines.push({ key: `incident:${row.target_key}`, line: `장애 “${clip(row.title, 80)}” ${at(row.opened_at)}부터 안 풀림` });
    for (const row of all(`SELECT r.id, r.title, COUNT(*) AS runs, SUM(u.status = 'error') AS errors FROM hubbot_routines r JOIN hubbot_routine_runs u ON u.routine_id = r.id AND u.started_at >= ?
        WHERE r.enabled = 1 GROUP BY r.id HAVING errors > 0`, nowMs - 2 * DAY_MS)) lines.push({ key: `routine:${row.id}`, line: `루틴 “${clip(row.title, 60)}” 이틀 동안 ${row.runs}번 중 ${row.errors}번 실패` });
    if (table("org_corrections")) for (const row of all("SELECT * FROM org_corrections WHERE state = 'failed' AND at > ?", iso(nowMs - 2 * DAY_MS))) {
      const line = lines.find((one) => one.key === `task:${row.task_id}`);
      if (line) line.line += ` | 허브봇이 ${at(row.at)}에 ${row.act}를 해 봤지만 안 풀림: ${clip(row.outcome, 60)}`;
    }
    return { now: at(nowMs), lines, bots: botLines(load) };
  }

  const messageLine = (row: Row, head = 260, tail = 200) => stamped(`message:${row.id} ${at(row.sent_at)} ${who(row.from_id)} → ${who(row.to_id)}${row.reply_to_id ? ` (message:${row.reply_to_id}에 답)` : ""}: ${ends(row.text, head, tail)}`, row.from_id, row.sent_at);
  const stateLine = (row: Row) => `state:${row.id} ${at(row.updated_at)} ${who(row.bot_id)} [${row.status}${row.superseded_by ? ", 옛것" : ""}] ${clip(row.topic, 70)}: ${ends(row.summary, 160, 120)}${row.next_action ? ` / 다음: ${clip(row.next_action, 100)}` : ""}`;

  function readTask(id: number): string {
    const task = one("SELECT * FROM tasks WHERE id = ?", id);
    if (!task) return "그런 업무가 없음";
    const owners = list(task.assignees_json).map(String);
    const workers = owners.filter((bot) => bot !== deps.hubBotId);
    const online = new Map(deps.listBots().map((bot) => [bot.id, bot.online]));
    const near = workers.length ? all(`SELECT * FROM messages WHERE ((from_id = ?1 AND to_id IN (SELECT value FROM json_each(?2))) OR (to_id = ?1 AND from_id IN (SELECT value FROM json_each(?2)))) AND ${NOT_SYSTEM} ORDER BY id DESC LIMIT 5`,
      deps.hubBotId, JSON.stringify(workers)).reverse() : [];
    return [
      `task:${id} “${clip(task.title, 140)}” 상태 ${task.status}, 만든 이 ${task.auto_created === 1 ? "허브봇" : "대표님"} ${at(task.created_at)}${task.due_at ? `, 기한 ${at(task.due_at)}` : ""}`,
      `담당: ${owners.map((bot) => `${who(bot)}(${bot}, ${bot === deps.hubBotId || online.get(bot) ? "연결됨" : "끊김"})`).join(", ") || "없음"}`,
      `내용: ${clip(task.description, 500) || "없음"}`, ...[deps.goalOf?.(id) ?? ""].filter(Boolean).map((goal) => `목표: ${clip(goal, 300)}`),
      "[일정]", ...all("SELECT * FROM bot_schedules WHERE task_id = ? ORDER BY scheduled_at DESC LIMIT 8", id).reverse().map((slot) => stamped(`${slotLine(slot)} (${who(slot.bot_id)}, 바뀐 때 ${at(slot.updated_at)} ${who(slot.updated_by)})${slot.why ? ` 까닭: ${clip(slot.why, 120)}` : ""}${slot.details ? ` 내용: ${ends(slot.details, 100, 140)}` : ""}`, slot.updated_by, slot.updated_at)),
      "[업무 기록]", ...(list(task.updates_json) as Row[]).slice(-7).map((entry) => stamped(`${at(entry.at)} ${who(entry.by)}${entry.kind ? `(${entry.kind})` : ""}: ${ends(entry.text, 220, 200)}`, entry.by, entry.at)),
      "[업무 방의 글]", ...all(`SELECT * FROM messages WHERE room_id = ? AND ${NOT_SYSTEM} ORDER BY id DESC LIMIT 5`, `task:${id}`).reverse().map((row) => messageLine(row)),
      "[허브봇과 담당 사이의 최근 글, 다른 일일 수도 있음]", ...near.map((row) => messageLine(row, 140, 120)),
      "[원장]", ...all("SELECT * FROM shared_states WHERE task_id = ? AND poison_flagged = 0 ORDER BY updated_at DESC LIMIT 4", id).map((row) => stamped(stateLine(row), row.bot_id, row.updated_at)),
      ...(table("org_corrections") ? all("SELECT * FROM org_corrections WHERE task_id = ? ORDER BY id DESC LIMIT 4", id).map((row) => `[바로잡은 이력] ${at(row.at)} ${row.act} → ${row.state}: ${clip(row.outcome, 100)}`) : []),
    ].join("\n");
  }

  function readItem(key: string): string {
    const [kind, ...rest] = key.trim().split(":");
    const id = rest.join(":");
    if (kind === "task") return readTask(Number(id));
    if (kind === "request" || kind === "message") return readMessages(Number(id), 2, 12);
    if (kind === "approval") {
      const row = one("SELECT * FROM human_approvals WHERE id = ?", Number(id));
      if (!row) return "그런 승인이 없음";
      const after = all(`SELECT * FROM messages WHERE (from_id = ?1 OR to_id = ?1) AND sent_at > ?2 AND ${NOT_SYSTEM} ORDER BY id LIMIT 8`, row.requester_id, row.decided_at ?? row.created_at);
      return [`approval:${id} “${clip(row.title, 160)}” 요청한 이 ${who(row.requester_id)} ${at(row.created_at)}, 상태 ${row.status}${row.decided_at ? ` ${at(row.decided_at)}` : ""}`, `내용: ${ends(row.summary, 600, 300)}`,
        `고른 것: ${clip(row.selected_option ?? row.decision_note, 200) || "없음"}`, "[그 뒤 요청한 이의 글, 다른 일일 수도 있음]", ...after.map((item) => messageLine(item, 180, 120))].join("\n");
    }
    if (kind === "room") {
      const row = one("SELECT * FROM chat_rooms WHERE id = ?", id);
      if (!row) return "그런 방이 없음";
      return [`room:${id} “${clip(row.name, 80)}” 만든 때 ${at(row.created_at)}, 들어 있는 이: ${list(row.members_json).map(String).map(who).join(", ")}`,
        ...all("SELECT id, title, status FROM tasks WHERE parent_room_id = ?1 OR room_id = ?1 OR source_room_id = ?1 ORDER BY id DESC LIMIT 8", id).map((task) => `task:${task.id} ${task.status} ${clip(task.title, 80)}`),
        "[글]", ...all(`SELECT * FROM messages WHERE room_id = ? AND ${NOT_SYSTEM} ORDER BY id DESC LIMIT 12`, id).reverse().map((item) => messageLine(item, 180, 140))].join("\n");
    }
    if (kind === "incident") return all("SELECT * FROM hub_open_incidents WHERE target_key = ?", id).map((row) => `장애 “${clip(row.title, 160)}” ${row.state}, ${at(row.opened_at)}부터${row.last_message_id ? `\n${readMessages(row.last_message_id, 1, 3)}` : ""}`).join("\n") || "그런 장애가 없음";
    if (kind === "routine") return all("SELECT * FROM hubbot_routine_runs WHERE routine_id = ? ORDER BY id DESC LIMIT 6", Number(id)).map((row) => `${at(row.started_at)} ${row.status}: ${clip(row.summary, 200)}`).join("\n");
    if (kind === "ledger") return all("SELECT * FROM shared_states WHERE bot_id = ? AND superseded_by IS NULL AND poison_flagged = 0 AND status IN ('in_progress', 'blocked') ORDER BY updated_at LIMIT 10", id).map(stateLine).join("\n");
    return "모르는 종류임";
  }

  function findBot(name: string): CaseBot | undefined {
    const wanted = name.trim().toLowerCase();
    const bots = deps.listBots();
    const exact = bots.find((item) => item.id === name.trim()) ?? bots.find((item) => item.name.toLowerCase() === wanted);
    // Part of a name is enough only when it can mean one bot.
    const near = wanted ? bots.filter((item) => item.name.toLowerCase().includes(wanted)) : [];
    return exact ?? (near.length === 1 ? near[0] : undefined);
  }

  function readBot(name: string): string {
    const bot = findBot(name);
    if (!bot) return `그런 봇이 없음. 있는 봇: ${deps.listBots().map((item) => item.name).join(", ")}`;
    const waiting = unanswered(bot.id);
    return [
      `${bot.name}(${bot.id}) ${bot.online ? "연결됨" : "끊김"}${bot.muted ? ", 알림 꺼짐" : ""}${bot.outside ? ", 외부 서비스의 봇" : ""}${bot.runsOn ? `, 도는 컴퓨터 ${bot.runsOn}` : ""}: ${clip(bot.does, 200)}`,
      `마지막 말: ${at(lastHeard(bot.id)) || "없음"}`,
      "[맡은 열린 업무]", ...all("SELECT id, title, status, assignees_json FROM tasks WHERE status IN ('queued', 'in_progress')").filter((task) => list(task.assignees_json).includes(bot.id)).slice(0, 15).map((task) => `task:${task.id} ${task.status} ${clip(task.title, 80)}`),
      "[다음 일정]", ...all("SELECT * FROM bot_schedules WHERE bot_id = ? AND status != 'done' ORDER BY scheduled_at LIMIT 6", bot.id).map(slotLine),
      "[허브봇이 보냈는데 그 뒤로 말이 없음]", ...waiting.map((row) => `message:${row.id} ${at(row.sent_at)}: ${clip(row.text, 160)}`),
      "[최근에 한 말]", ...all(`SELECT * FROM messages WHERE from_id = ? AND ${NOT_SYSTEM} ORDER BY id DESC LIMIT 6`, bot.id).reverse().map((row) => messageLine(row, 200, 160)),
    ].join("\n");
  }

  function search(raw: string, days: number): string {
    const words = [...new Set(flat(raw).toLowerCase().split(" ").map((word) => word.replace(/^[#"'“”]+|["'“”]+$/g, "")).filter((word) => word.length > 1))].slice(0, 6);
    if (!words.length) return "찾을 낱말이 없음";
    const since = iso(Date.now() - Math.min(30, Math.max(1, days)) * DAY_MS);
    const score = (value: string) => { const lower = value.toLowerCase(); return words.filter((word) => lower.includes(word)).length; };
    const like = (column: string) => `(${words.map(() => `LOWER(${column}) LIKE ?`).join(" OR ")})`;
    const args = words.map((word) => `%${word}%`);
    const best = (rows: Row[], get: (row: Row) => string, max: number) => rows.map((row) => ({ row, hits: score(get(row)) })).sort((a, b) => b.hits - a.hits).slice(0, max).map((item) => item.row);
    const messages = best(all(`SELECT * FROM messages WHERE ${like("text")} AND sent_at > ? AND ${NOT_SYSTEM} ORDER BY id DESC LIMIT 200`, ...args, since), (row) => row.text, 8);
    const states = best(all(`SELECT * FROM shared_states WHERE ${like("topic || ' ' || summary")} AND updated_at > ? AND poison_flagged = 0 ORDER BY id DESC LIMIT 100`, ...args, since), (row) => `${row.topic} ${row.summary}`, 4);
    const tasks = best(all(`SELECT * FROM tasks WHERE ${like("title || ' ' || description")} ORDER BY id DESC LIMIT 100`, ...args), (row) => `${row.title} ${row.description}`, 5);
    const approvals = best(all(`SELECT * FROM human_approvals WHERE ${like("title || ' ' || summary")} AND created_at > ? ORDER BY id DESC LIMIT 50`, ...args, since), (row) => `${row.title} ${row.summary}`, 3);
    const out = [...tasks.map((row) => `task:${row.id} ${row.status} ${clip(row.title, 90)} (바뀐 때 ${at(row.updated_at)})`), ...approvals.map((row) => `approval:${row.id} ${row.status} ${clip(row.title, 90)}`),
      ...states.map((row) => stamped(stateLine(row), row.bot_id, row.updated_at)), ...messages.sort((a, b) => a.id - b.id).map((row) => messageLine(row, 160, 140))];
    return out.join("\n") || "그 낱말로는 나온 것이 없음";
  }

  function readMessages(id: number, before: number, after: number): string {
    const row = one("SELECT * FROM messages WHERE id = ?", id);
    if (!row) return "그런 글이 없음";
    const room = row.room_id;
    const around = room ? [...all("SELECT * FROM messages WHERE room_id = ? AND id < ? ORDER BY id DESC LIMIT ?", room, id, Math.min(10, Math.max(0, before))).reverse(), row, ...all("SELECT * FROM messages WHERE room_id = ? AND id > ? ORDER BY id LIMIT ?", room, id, Math.min(15, Math.max(0, after)))] : [row];
    return [`방 ${room ?? "없음"}`, ...around.map((item) => item.id === id ? messageLine(item, 1500, 500) : messageLine(item, 200, 160))].join("\n");
  }

  const cut = (out: string) => out.length <= TOOL_CHARS ? out : `${out.slice(0, TOOL_CHARS)}\n(길어서 여기서 자름)`;

  function run(call: ToolCall, botsRead: Set<string>): string | null {
    const args = call.arguments ?? {};
    const number = (value: unknown, fallback: number) => Number.isFinite(Number(value)) && value !== undefined && value !== null ? Number(value) : fallback;
    try {
      switch (call.name) {
        case "read_item": return cut(readItem(String(args.key ?? "")));
        case "read_bot": {
          const bot = findBot(String(args.bot ?? ""));
          if (bot) botsRead.add(bot.id);
          return cut(readBot(String(args.bot ?? "")));
        }
        case "search": return cut(search(String(args.words ?? ""), number(args.days, 5)));
        case "read_messages": return cut(readMessages(number(args.message_id, 0), number(args.before, 4), number(args.after, 6)));
        default: return "없는 도구임";
      }
    } catch (error) {
      console.warn(`[org-cases] ${call.name}: ${error instanceof Error ? error.message : String(error)}`);
      return null;
    }
  }

  // -- Limits --------------------------------------------------------------

  function used(nowMs: number): { cases: number; board: number; tokens: number } {
    const since = iso(nowMs - DAY_MS);
    const own = one("SELECT COALESCE(SUM(key != ''), 0) AS cases, COALESCE(SUM(key != '' AND source = 'board'), 0) AS board, COALESCE(SUM(input_tokens + output_tokens), 0) AS tokens FROM org_case_notes WHERE at > ?", since)!;
    const review = one("SELECT COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0) AS tokens FROM org_review_looks WHERE at > ?", since)!;
    return { cases: Number(own.cases), board: Number(own.board), tokens: Number(own.tokens) + Number(review.tokens) };
  }

  /** Is there room for one more case today? `unattended`: nobody is on it, so it may use what is kept back. */
  function mayRead(source: CaseSource, nowMs: number, unattended = false): boolean {
    if (settings.mode === "off") return false;
    const { cases, board, tokens } = used(nowMs);
    const share = unattended ? 1 : ORDINARY_SHARE;
    return cases < Math.ceil(settings.casesPerDay * share) && tokens < settings.tokensPerDay * share && (source !== "board" || board < Math.floor(settings.casesPerDay * BOARD_SHARE));
  }

  /** How long a case waits after its reading broke off. What failed again and again costs as much as what worked. */
  function brokenWaitMs(key: string, nowMs: number): number {
    const broken = Number(one("SELECT COUNT(*) AS n FROM org_case_notes WHERE key = ? AND error != '' AND at > ?", key, iso(nowMs - DAY_MS))!.n);
    return BROKEN_BASE_MS * 4 ** (Math.min(Math.max(broken, 1), MAX_BROKEN) - 1);
  }

  // -- Notes ---------------------------------------------------------------

  function lastNote(key: string): CaseNote | null {
    return one("SELECT * FROM org_case_notes WHERE key = ? AND error = '' ORDER BY id DESC LIMIT 1", key) as CaseNote | null;
  }

  const KEEP_MS = 60 * DAY_MS;

  function write(note: Partial<CaseNote> & Pick<CaseNote, "key" | "source">): void {
    const row = { at: iso(Date.now()), mode: settings.mode, evidence_json: "[]", ...note } as Record<string, unknown>;
    db.run("DELETE FROM org_case_notes WHERE at < ?", [iso(Date.now() - KEEP_MS)]);
    const names = NOTE_COLUMNS.filter((name) => row[name] !== undefined);
    db.run(`INSERT INTO org_case_notes (${names.join(", ")}) VALUES (${names.map(() => "?").join(", ")})`, names.map((name) => row[name] as string | number));
  }

  /** Decisions that could not wait for the briefing. Kept here, so that a restart does not lift their limit. */
  const askedNow = (sinceIso: string) => Number(one("SELECT COUNT(*) AS n FROM org_case_notes WHERE key = '' AND guard = 'asked now' AND at > ?", sinceIso)!.n);
  const noteAsked = (title: string) => write({ key: "", source: "review", guard: "asked now", title });

  /** Cases that HubBot took on and has not finished. */
  function openKeys(nowMs: number): Map<string, CaseNote> {
    const rows = all(`SELECT * FROM org_case_notes WHERE id IN (SELECT MAX(id) FROM org_case_notes WHERE key != '' AND error = '' AND mode = 'act' GROUP BY key)
        AND final_verdict IN ('waiting', 'problem') AND at > ?`, iso(nowMs - 14 * DAY_MS)) as CaseNote[];
    return new Map(rows.map((row) => [row.key, row]));
  }

  function before(key: string): string {
    const rows = all("SELECT * FROM org_case_notes WHERE key = ? AND error = '' AND at > ? ORDER BY id DESC LIMIT 3", key, iso(Date.now() - 14 * DAY_MS)).reverse() as CaseNote[];
    const last = rows.at(-1);
    if (!last) return "";
    const act = (row: CaseNote) => `${row.final_act || row.act}${row.bot_id ? ` (${who(row.bot_id)})` : ""}`;
    return [
      ...rows.slice(0, -1).map((row) => `${at(row.at)}: ${row.final_verdict || row.verdict}, ${act(row)}. ${row.summary}`),
      `본 때: ${at(last.at)}`, `판단: ${last.final_verdict || last.verdict}. ${last.cause}`,
      `하기로 한 일: ${act(last)}${last.message ? ` “${last.message}”` : ""}. ${last.mode === "act" ? "실제로 했는지는 기록에서 확인할 것" : "적어 두기만 했고 하지는 않았음"}`,
      `끝난 기준: ${last.done_when}`, `찾아본 것: ${last.checked}`, last.missing ? `아직 모르는 것: ${last.missing}` : "",
    ].filter(Boolean).join("\n");
  }

  /** When the newest record behind this evidence was written. "" when none has a time. */
  const newest = (evidence: Evidence[]): string => evidence.map((one) => one.at).sort().at(-1) ?? "";

  // -- Picking -------------------------------------------------------------

  function pickDue(nowMs: number): boolean {
    const last = one("SELECT MAX(at) AS at FROM org_case_notes WHERE key = '' AND source = 'board'")?.at;
    return (!last || last < iso(nowMs - settings.pickGapMs)) && mayRead("board", nowMs);
  }

  function parsePicks(raw: string, lines: Map<string, string>, max: number): Array<{ key: string; what: string }> | null {
    const rows: Array<{ key?: unknown; what?: unknown }> = [];
    try {
      const parsed = JSON.parse(raw.slice(raw.indexOf("{"), raw.lastIndexOf("}") + 1)) as { open?: unknown };
      if (!Array.isArray(parsed.open)) return null;
      rows.push(...parsed.open);
    } catch {
      // Cut off in the middle: what stands complete still counts.
      for (const match of raw.matchAll(/\{[^{}]*"key"[^{}]*\}/g)) try { rows.push(JSON.parse(match[0])); } catch { /* not one of them */ }
      if (!rows.length) return null;
    }
    const out = new Map<string, string>();
    for (const row of rows) if (row && typeof row.key === "string" && lines.has(row.key) && !out.has(row.key)) out.set(row.key, clip(row.what, 200));
    return [...out].slice(0, max).map(([key, what]) => ({ key, what }));
  }

  /** Rows that deserve a look, most pressing first. `skip`: what the review reads anyway. */
  async function pick(skip: Set<string>): Promise<Array<{ key: string; what: string; line: string }>> {
    const nowMs = Date.now();
    const whole = board();
    const lines = new Map(whole.lines.filter((row) => {
      if (skip.has(row.key)) return false;
      const last = lastNote(row.key);
      return !last || (last.line !== row.line && last.next_at <= iso(nowMs)) || last.at < iso(nowMs - SAME_ROW_MS);
    }).map((row) => [row.key, row.line]));
    const use = { input: 0, cached: 0, output: 0 };
    let picked: Array<{ key: string; what: string }> | null = lines.size ? null : [];
    let error = "";
    for (const max of [MAX_PICKS, RETRY_PICKS]) {
      if (picked) break;
      const body = JSON.stringify({ now: whole.now, time_zone: deps.timeZone(), max, board: [...lines].map(([key, line]) => `${key} | ${line}`), bots: whole.bots });
      const round = await deps.ask("pick", [{ role: "user", content: body }], MAX_CASE_MS).catch(() => null);
      if (!round?.ok) { error = round?.error ?? "no answer"; break; }
      use.input += round.input; use.cached += round.cached; use.output += round.output;
      picked = parsePicks(round.text, lines, max);
      error = picked ? "" : `unusable pick: ${clip(round.text, 120)}`;
    }
    // Written also when it failed: the next try waits its time.
    write({
      key: "", source: "board", summary: (picked ?? []).map((row) => row.key).join(", "), checked: `${lines.size} rows`, error: clip(error, 200),
      input_tokens: use.input, cached_tokens: use.cached, output_tokens: use.output, seconds: Math.round((Date.now() - nowMs) / 1000),
    });
    return (picked ?? []).map((row) => ({ ...row, line: lines.get(row.key)! }));
  }

  // -- One case ------------------------------------------------------------

  function conclusionOf(raw: Record<string, unknown>, read: ReadLine[]): Conclusion | null {
    const { verdict } = raw;
    if (verdict !== "fine" && verdict !== "waiting" && verdict !== "problem") return null;
    const line = (value: unknown, max: number) => clip(typeof value === "string" ? value : "", max);
    const hours = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : null;
    return {
      verdict, act: line(raw.act, 20) || "none", cause: line(raw.cause, 240), bot_id: line(raw.bot_id, 80), message: line(raw.message, 600), in_hours: hours(raw.in_hours),
      done_when: line(raw.done_when, 160), check_after_hours: hours(raw.check_after_hours), summary: line(raw.summary, 200), checked: line(raw.checked, 400), missing: line(raw.missing, 200),
      needs: typeof raw.needs === "string" && raw.needs.trim() ? line(raw.needs, 160).replace(/^(없음|없습니다|none|-)[.]?$/iu, "") : null,
      evidence: groundedEvidence(raw.evidence, read),
    };
  }

  /**
   * Reads on with the read-only tools until `finish` is called. Never throws, and
   * changes nothing. What was read lands in `read`, so that quotes can be checked.
   */
  /**
   * `check` says what is wrong with a conclusion, or "". HubBot then hears it in the
   * same talk and corrects it, instead of reading everything again another time.
   * `callMs` is what one answer may take, also the last one.
   */
  async function talk(ask: { read: CaseStep; last: CaseStep; finish: string; tokensLeft: number; maxMs?: number; callMs?: number; check?: (args: Record<string, unknown>, botsRead: Set<string>) => string },
    open: (reading: (look: () => string | null) => string | null) => string, read: ReadLine[]): Promise<TalkResult> {
    const startMs = Date.now();
    const maxMs = ask.maxMs ?? MAX_CASE_MS;
    const reading = (look: () => string | null): string | null => {
      stamps = new Map();
      try {
        const out = look();
        if (out !== null) for (const line of out.split("\n").map(flat).filter(Boolean)) read.push({ text: line, at: stamps.get(line) ?? "" });
        return out;
      } finally {
        stamps = null;
      }
    };
    const botsRead = new Set<string>();
    const messages: Message[] = [{ role: "user", content: open(reading) }];
    const sum = { input: 0, cached: 0, output: 0 };
    const end = (args: Record<string, unknown> | null, rounds: number, error?: string): TalkResult =>
      ({ args, botsRead, rounds, ...sum, seconds: Math.round((Date.now() - startMs) / 1000), ...(error ? { error: clip(error, 200) } : {}) });
    let retried = false;
    let urged = 0;
    let fixes = 0;
    // Each correction leaves room to read once more and conclude.
    for (let round = 1; round <= MAX_ROUNDS + fixes * 2 + urged; round += 1) {
      const last = urged > 0 || round >= MAX_ROUNDS + fixes * 2 || sum.input + sum.output >= ask.tokensLeft || Date.now() - startMs > maxMs;
      // The conclusion still gets its time when the reading has used up its own.
      const answer = await deps.ask(last ? ask.last : ask.read, messages, ask.callMs ?? Math.max(CONCLUDE_MS, maxMs - (Date.now() - startMs))).catch(() => null);
      if (!answer?.ok) {
        // One hiccup does not throw away what was read so far, nor does an answer that took all the time left: the conclusion is still asked for.
        if (last || (retried && Date.now() - startMs <= maxMs)) return end(null, round, answer?.error ?? "no answer");
        retried = true;
        continue;
      }
      sum.input += answer.input; sum.cached += answer.cached; sum.output += answer.output;
      const done = answer.toolCalls.find((call) => call.name === ask.finish);
      if (done) {
        const wrong = ask.check?.(done.arguments ?? {}, botsRead) ?? "";
        if (!wrong) return end(done.arguments ?? {}, round);
        if (fixes === MAX_FIXES) return end(null, round, `refused: ${wrong}`);
        fixes += 1;
        messages.push({ role: "assistant", content: answer.text, tool_calls: answer.toolCalls });
        messages.push({ role: "tool", content: "", tool_results: answer.toolCalls.map((call) => ({ call_id: call.id, tool_name: call.name, is_error: true,
          content: call === done ? `받지 못했습니다. ${wrong}\n고쳐서 ${ask.finish}을(를) 다시 불러 주세요.` : "읽지 않았습니다. 필요하면 다시 부르세요." })) });
        continue;
      }
      if (last) {
        if (urged) return end(null, round, "no conclusion");
        // Everything is read and paid for. One more plain request costs little next to reading it all again.
        urged = 1;
        messages.push({ role: "assistant", content: answer.text || "(빈 답)", ...(answer.toolCalls.length ? { tool_calls: answer.toolCalls } : {}) });
        const only = `더 읽을 수 없습니다. 지금까지 읽은 것만으로 ${ask.finish} 도구를 불러 결론을 적어 주세요. 모르는 것은 모른다고 적으면 됩니다.`;
        messages.push(answer.toolCalls.length ? { role: "tool", content: "", tool_results: answer.toolCalls.map((call) => ({ call_id: call.id, tool_name: call.name, content: only, is_error: true })) } : { role: "user", content: only });
        continue;
      }
      if (!answer.toolCalls.length) {
        messages.push({ role: "assistant", content: answer.text || "(빈 답)" }, { role: "user", content: `결론은 ${ask.finish} 도구로 적어 주세요.` });
        continue;
      }
      messages.push({ role: "assistant", content: answer.text, tool_calls: answer.toolCalls });
      messages.push({ role: "tool", content: "", tool_results: answer.toolCalls.map((call, index) => {
        const out = index < MAX_CALLS_PER_ROUND ? reading(() => run(call, botsRead)) : "한 번에 네 개까지만 읽습니다. 필요하면 다음에 다시 부르세요.";
        return { call_id: call.id, tool_name: call.name, content: `${out ?? "읽지 못했습니다."}${round === MAX_ROUNDS + fixes * 2 - 1 ? "\n(다음에는 결론만 적을 수 있습니다.)" : ""}`, is_error: out === null };
      }) });
    }
    return end(null, MAX_ROUNDS + fixes * 2, "no conclusion");
  }

  /** One case, read by HubBot itself. Never throws, and changes nothing. */
  async function investigate(item: CaseAsk): Promise<CaseFinding> {
    const startMs = Date.now();
    const known = ["task", "approval", "request", "room", "incident", "routine"].includes(item.key.split(":")[0]!);
    // HubBot's own guesses and notes are not among these: they prove nothing.
    const read: ReadLine[] = (item.seen ?? []).map((text) => ({ text: flat(text), at: "" }));
    const found = await talk({ read: "read", last: "conclude", finish: "conclude", tokensLeft: settings.tokensPerDay - used(startMs).tokens }, (reading) => {
      const first = reading(() => [known ? cut(readItem(item.key)) : "", item.records ? cut(deps.redact(item.records)) : ""].filter(Boolean).join("\n"))!;
      const past = before(item.key);
      const bots = botLines();
      read.push(...bots.map((line) => ({ text: flat(line), at: "" })));
      return [
        `지금 ${at(startMs)} (${deps.timeZone()})`, `사건 ${item.key}. 확인할 것: ${item.what}`, item.seen?.length ? `[코드가 본 것]\n${item.seen.join("\n")}` : "", past ? `[지난번에 본 결과]\n${past}` : "", `[기록]\n${first}`,
        `[지금 바로잡을 수 있는 것]\n${item.canFix?.join("\n") || "없음. ask_bot, decide, tell만 고를 수 있음"}`, `[봇]\n${bots.join("\n")}`,
        item.others?.length ? `[같이 본 사건]\n${item.others.join("\n")}` : "",
      ].filter(Boolean).join("\n\n");
    }, read);
    const { args, ...rest } = found;
    const conclusion = args ? conclusionOf(args, read) : null;
    return { key: item.key, ...rest, conclusion, ...(args && !conclusion ? { error: "unusable conclusion" } : {}) };
  }

  /** What it costs and how often its conclusion differed, for HubBot's own audit and for people. */
  function report(): Record<string, unknown> {
    const nowMs = Date.now();
    const rows = all("SELECT * FROM org_case_notes WHERE key != '' AND at > ? ORDER BY id DESC", iso(nowMs - DAY_MS)) as CaseNote[];
    return {
      mode: settings.mode, last_day: { ...used(nowMs), failed: rows.filter((row) => row.error).length, limits: { cases: settings.casesPerDay, tokens: settings.tokensPerDay } },
      changed: rows.filter((row) => !row.error && row.first_verdict && (row.first_verdict !== row.final_verdict || row.first_act !== row.final_act)).slice(0, 20)
        .map((row) => ({ at: row.at, key: row.key, title: row.title, first: `${row.first_verdict} ${row.first_act}`.trim(), then: `${row.final_verdict} ${row.final_act}`.trim(), summary: row.summary })),
    };
  }

  return { mode: settings.mode, mayRead, brokenWaitMs, pickDue, pick, investigate, talk, botLines, write, lastNote, openKeys, newest, askedNow, noteAsked, report };
}

export type OrgCases = ReturnType<typeof createOrgCases>;
