// A hub that works like a company: goals that are pursued, not orders carried out.
//
// The owner says where the company goes. Departments ("units") each hold one goal
// and the few numbers that show whether it is getting closer. HubBot, as chief of
// staff, then keeps one round going per department:
//
//   measure  The numbers are read again: by the bot that can see them, or counted
//            by the hub itself. A number nobody could read is "unread", never 0.
//   judge    Code compares what each piece of work was expected to move with what
//            did move. HubBot only says why, and what was learned.
//   plan     At most three pieces of work, each tied to a result it should move
//            and by how much. No evidence yet means a small try or a question first.
//   work     The plan becomes ordinary tasks with an owner and a date. The
//            organization review follows them like any other work.
//   again    On the review date the round closes and the next one starts from it.
//
// Counting posts or reports is activity. It may be shown, and it never decides
// whether a round worked.
//
// Everything about a business (names, goals, numbers, who does what) is data. A
// role that nobody fills is HubBot's, so a hub with one bot and one goal works the
// same way. What only the owner may decide goes to them on one card per round.
//
//   PEERS_COMPANY=off     (default) data and views only, no round runs
//   PEERS_COMPANY=record  rounds are measured, judged and planned; no task is made
//   PEERS_COMPANY=act     the plan is carried out

import type { Database } from "bun:sqlite";
import { groundedEvidence, type CaseBot, type CaseStep, type Evidence, type OrgCases, type ReadLine } from "./org_cases";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

export const COMPANY_MESSAGE_PREFIX = "[실적 재기]";

const MAX_BETS = 3;
/** One talk of HubBot's about one department. */
const TALK_TOKENS = 250_000;
const TALK_MS = 10 * MINUTE_MS;
/** After an answer that never came, or that was no use. */
const RETRY_MS = 30 * MINUTE_MS;
const MAX_FAILURES = 4;
/** How long a reader has, and when it is asked a second and last time. */
const ASK_AGAIN_MS = 4 * HOUR_MS;
const GIVE_UP_MS = 24 * HOUR_MS;
/** A bot may answer in several messages. */
const SETTLE_MS = 3 * MINUTE_MS;
/** A reading this fresh still says how things stand. */
const FRESH_MS = 2 * DAY_MS;
/** A running total needs this much time between two readings to show a pace. */
const PACE_MS = 20 * HOUR_MS;
/** With all its work finished, a round may close before its date, but not at once: results take time to show. */
const EARLY_MS = 3 * DAY_MS;
/** Half of what was expected counts as moved. */
const MOVED_SHARE = 0.5;
const UNREAD_TO_ASK = 2;
const STUCK_ROUNDS = 2;

const BET_LABEL: Record<BetKind, string> = { research: "알아보기", poc: "작게 해 보기", execute: "실행" };
const OUTCOME_LABEL: Record<Outcome, string> = { moved: "움직임", flat: "그대로", worse: "나빠짐", unread: "못 잼", not_done: "일이 안 끝남", dropped: "하지 않기로 함" };

export type CompanyMode = "off" | "record" | "act";
export type BetKind = "research" | "poc" | "execute";
export type Outcome = "moved" | "flat" | "worse" | "unread" | "not_done" | "dropped";
/** `now`: how much there is. `total`: a counter that only grows, judged by its pace per week. `7d`, `28d`, `day`: over that long. */
export const WINDOWS = ["now", "total", "day", "7d", "28d"] as const;
export type Window = (typeof WINDOWS)[number];
/** Where a number comes from. Two sources of the same thing often differ, so they are never compared. */
export const SOURCES = ["public", "admin", "bot", "hub"] as const;
export type Source = (typeof SOURCES)[number];

export interface UnitRow {
  id: number; parent_id: number | null; name: string; goal: string; words: string; roles_json: string; room_id: string | null;
  status: "active" | "paused" | "closed"; review_days: number; approval_id: number | null; created_at: string; updated_at: string; version: number;
}
export interface MeasureRow {
  id: number; unit_id: number; name: string; unit: string; kind: "result" | "activity"; better: "up" | "down"; window: Window; source: Source;
  reader_bot_id: string; how: string; target: number | null; target_by: string; target_state: "proposed" | "confirmed"; read_days: number; active: number;
}
export interface ReadingRow { id: number; measure_id: number; value: number | null; note: string; read_at: string; source_ref: string; by_id: string }
export interface Bet {
  kind: BetKind; title: string; bot_id: string; message: string; measure_id: number;
  /** By how much the measure should change, in its own unit. Always towards the goal. */
  expect: number; done_when: string; days: number;
  task_id?: number;
  /** Waits for the owner's yes on the round's card. */
  held?: boolean;
  outcome?: Outcome; before?: number | null; after?: number | null;
}
export interface CycleRow {
  id: number; unit_id: number; no: number; state: "draft" | "running" | "done"; started_at: string; review_at: string; situation: string; because: string; changed: string;
  bets_json: string; learned: string; verdict: "" | "keep" | "change" | "stop"; evidence_json: string; approval_id: number | null; done_at: string;
}
interface AskRow { id: number; unit_id: number; bot_id: string; measure_ids_json: string; message_ids_json: string; asked_at: string; tries: number; state: "waiting" | "done" }

export class CompanyError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) {
    super(message);
    this.name = "CompanyError";
  }
}

export interface CompanyDeps {
  db: Database;
  mode: CompanyMode;
  hubBotId: string;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** True only while the person lets HubBot act without asking. */
  mayAct: () => boolean;
  listBots: () => CaseBot[];
  peerLabel: (id: string) => string;
  timeZone: () => string;
  redact: (text: string) => string;
  talk: OrgCases["talk"];
  botLines: OrgCases["botLines"];
  /** One question without tools. */
  ask: (step: CaseStep, text: string) => Promise<{ text: string; tokens: number } | null>;
  sendToBot: (botId: string, text: string) => number | null;
  reconnect: (botId: string) => boolean;
  /** False when a person has to decide first, null when no judgement came. */
  mayGoAhead: (what: string, text: string) => Promise<boolean | null>;
  createTask: (task: { title: string; description: string; botId: string; dueAt: string; startAt: string; theme: string; why: string; roomId: string | null }) => number | null;
  /** One card for the owner. Null when it could not be made. */
  askPerson: (card: { title: string; summary: string }) => number | null;
  approval: (id: number) => { status: string; note: string } | null;
  queueBriefing: (item: { key: string; decision: boolean; title: string; summary: string }) => void;
  /** Numbers the hub counts by itself, by name. */
  hubCounts: Record<string, { label: string; count: () => number }>;
  onChange: () => void;
  settings: { tickMs: number; tokensPerWeek: number };
}

type Row = Record<string, any>;
const iso = (ms: number): string => new Date(ms).toISOString();
const flat = (value: unknown): string => String(value ?? "").replace(/\s+/g, " ").trim();
const parse = <T>(raw: unknown, fallback: T): T => { try { return (JSON.parse(String(raw ?? "")) ?? fallback) as T; } catch { return fallback; } };
const round = (value: number): number => Math.round(value * 100) / 100;
const PLACE = "hub_id TEXT NOT NULL DEFAULT 'default'";

export function ensureCompanySchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS company_units (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, parent_id INTEGER, name TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', words TEXT NOT NULL DEFAULT '',
    roles_json TEXT NOT NULL DEFAULT '{}', room_id TEXT, status TEXT NOT NULL DEFAULT 'active', review_days INTEGER NOT NULL DEFAULT 7, approval_id INTEGER,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)`);
  db.run(`CREATE TABLE IF NOT EXISTS company_measures (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, unit_id INTEGER NOT NULL, name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'result',
    better TEXT NOT NULL DEFAULT 'up', window TEXT NOT NULL DEFAULT 'now', source TEXT NOT NULL DEFAULT 'bot', reader_bot_id TEXT NOT NULL DEFAULT '', how TEXT NOT NULL DEFAULT '',
    target REAL, target_by TEXT NOT NULL DEFAULT '', target_state TEXT NOT NULL DEFAULT 'proposed', read_days INTEGER NOT NULL DEFAULT 7, active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL)`);
  db.run(`CREATE TABLE IF NOT EXISTS company_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, measure_id INTEGER NOT NULL, value REAL, note TEXT NOT NULL DEFAULT '', read_at TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '', by_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)`);
  db.run(`CREATE TABLE IF NOT EXISTS company_cycles (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, unit_id INTEGER NOT NULL, no INTEGER NOT NULL, state TEXT NOT NULL, started_at TEXT NOT NULL, review_at TEXT NOT NULL,
    situation TEXT NOT NULL DEFAULT '', because TEXT NOT NULL DEFAULT '', changed TEXT NOT NULL DEFAULT '', bets_json TEXT NOT NULL DEFAULT '[]', learned TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL DEFAULT '', evidence_json TEXT NOT NULL DEFAULT '[]', approval_id INTEGER, done_at TEXT NOT NULL DEFAULT '')`);
  db.run(`CREATE TABLE IF NOT EXISTS company_asks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, unit_id INTEGER NOT NULL, bot_id TEXT NOT NULL, measure_ids_json TEXT NOT NULL, message_ids_json TEXT NOT NULL,
    asked_at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'waiting')`);
  // Every talk, useful or not: what the weekly share of tokens is counted from.
  db.run(`CREATE TABLE IF NOT EXISTS company_talks (id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, unit_id INTEGER NOT NULL, step TEXT NOT NULL, at TEXT NOT NULL, tokens INTEGER NOT NULL, error TEXT NOT NULL DEFAULT '')`);
  db.run("CREATE INDEX IF NOT EXISTS idx_company_readings ON company_readings(measure_id, read_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_company_cycles ON company_cycles(unit_id, no)");
  // At most one round runs per department, whatever happens to the process in between.
  db.run("CREATE UNIQUE INDEX IF NOT EXISTS idx_company_cycles_running ON company_cycles(unit_id) WHERE state = 'running'");
}

/**
 * What a bot wrote about one measure: `지표 12 = 1,052 (when, where)` or
 * `지표 12 = 못 읽음 (why)`. Null when it said nothing about it.
 */
export function readingIn(text: string, measureId: number): { value: number | null; note: string } | null {
  const line = new RegExp(`지표\\s*#?${measureId}(?!\\d)[^=\\n]{0,80}=\\s*([^\\n]+)`, "u").exec(text.replace(/[*\`]/g, ""))?.[1]?.trim();
  if (!line) return null;
  const number = /^([-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?!\s*(?:[~만천억]|[-–/.]\s*\d|[kKmM]\b)|[\d,.]*\d)/u.exec(line);
  if (number) return { value: Number(number[1]!.replace(/,/g, "")), note: line.slice(number[0].length).trim().slice(0, 200) };
  return /못\s?(읽|잼|쟀)|확인\s?불가|미수집|unread|n\/a/iu.test(line) ? { value: null, note: line.slice(0, 200) } : null;
}

export function createCompanyModule(deps: CompanyDeps) {
  const { db } = deps;
  const all = <T = Row>(sql: string, ...args: any[]) => db.query(sql).all(...args) as T[];
  const one = <T = Row>(sql: string, ...args: any[]) => db.query(sql).get(...args) as T | null;
  const clip = (value: unknown, max: number): string => { const line = flat(deps.redact(String(value ?? ""))); return line.length <= max ? line : `${line.slice(0, max - 1)}…`; };
  const day = (value: string): string => value ? new Intl.DateTimeFormat("sv-SE", { timeZone: deps.timeZone() }).format(new Date(value)) : "";
  const who = (id: string): string => !id || id === deps.hubBotId ? "허브봇" : deps.peerLabel(id);
  let running = false;
  let timer: ReturnType<typeof setInterval> | null = null;
  /** Lost on restart, which only means one try sooner. */
  const rest = new Map<number, { until: number; failures: number }>();

  // -- Data ----------------------------------------------------------------

  const units = () => all<UnitRow>("SELECT * FROM company_units WHERE status != 'closed' ORDER BY parent_id IS NOT NULL, id");
  const unitOf = (id: number) => one<UnitRow>("SELECT * FROM company_units WHERE id = ?", id);
  const measuresOf = (unitId: number) => all<MeasureRow>("SELECT * FROM company_measures WHERE unit_id = ? AND active = 1 ORDER BY kind DESC, id", unitId);
  const cyclesOf = (unitId: number, limit: number) => all<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state != 'draft' ORDER BY no DESC LIMIT ?", unitId, limit);
  const running_ = (unitId: number) => one<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'running'", unitId);
  const betsOf = (cycle: CycleRow): Bet[] => parse<Bet[]>(cycle.bets_json, []);
  const saveBets = (cycle: CycleRow, bets: Bet[]) => { cycle.bets_json = JSON.stringify(bets); db.run("UPDATE company_cycles SET bets_json = ? WHERE id = ?", [cycle.bets_json, cycle.id]); };
  const readings = (measureId: number, until = iso(Date.now())) => all<ReadingRow>("SELECT * FROM company_readings WHERE measure_id = ? AND read_at <= ? ORDER BY read_at, id", measureId, until);

  /**
   * How a measure stands at a time, in the terms it is judged by: a running total
   * by its pace per week since `from`, everything else by its newest value.
   */
  function standing(measure: MeasureRow, until = iso(Date.now()), from = ""): { value: number | null; at: string } {
    const known = readings(measure.id, until).filter((row) => row.value !== null);
    const last = known.at(-1);
    if (!last) return { value: null, at: "" };
    if (from && last.read_at < from) return { value: null, at: last.read_at };
    if (measure.window !== "total") return { value: last.value, at: last.read_at };
    // Counted from the reading at `from`, or else from about one interval ago.
    const lastMs = Date.parse(last.read_at);
    const start = from || iso(lastMs - Math.max(8, measure.read_days + 1) * DAY_MS);
    const earlier = known.filter((row) => Date.parse(row.read_at) <= lastMs - PACE_MS);
    const first = (from ? earlier.filter((row) => row.read_at <= start).at(-1) : undefined) ?? earlier.find((row) => row.read_at >= start) ?? earlier.at(-1);
    return { value: first ? round(((last.value! - first.value!) / (lastMs - Date.parse(first.read_at))) * 7 * DAY_MS) : null, at: last.read_at };
  }
  const unitLabel = (measure: MeasureRow): string => `${measure.unit}${measure.window === "total" ? "/주" : ""}`;
  const said = (measure: MeasureRow, value: number | null): string => value === null ? "못 잼" : `${value.toLocaleString("en-US")}${unitLabel(measure)}`;

  function record(measure: MeasureRow, reading: { value: number | null; note?: string; at?: string; ref?: string; by: string }): void {
    db.run("INSERT INTO company_readings (measure_id, value, note, read_at, source_ref, by_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
      [measure.id, reading.value, clip(reading.note, 200), reading.at ?? iso(Date.now()), reading.ref ?? "", reading.by, iso(Date.now())]);
  }

  /** What a task is for, for whoever works on it or looks into it. "" when it belongs to no goal. */
  function goalOf(taskId: number): string {
    for (const cycle of all<CycleRow>("SELECT * FROM company_cycles WHERE state != 'draft' AND EXISTS (SELECT 1 FROM json_each(bets_json) WHERE json_extract(value, '$.task_id') = ?) ORDER BY id DESC LIMIT 1", taskId)) {
      const bet = betsOf(cycle).find((item) => item.task_id === taskId);
      const unit = bet && unitOf(cycle.unit_id);
      const measure = bet && one<MeasureRow>("SELECT * FROM company_measures WHERE id = ?", bet.measure_id);
      if (unit && measure) return `${unit.name}: ${unit.goal}. 이 일로 "${measure.name}"을(를) ${bet.expect > 0 ? "+" : ""}${bet.expect}${unitLabel(measure)} 움직이려는 것. 평가 ${day(cycle.review_at)}`;
    }
    return "";
  }

  // -- Writing the company down (a person, or HubBot with the person's yes) --

  const refuse = (message: string) => new CompanyError(message, 400, "invalid_company");
  function text(value: unknown, max: number, name: string, required = false): string {
    const out = flat(typeof value === "string" ? value : "");
    if (required && !out) throw refuse(`${name} is required`);
    if (out.length > max) throw refuse(`${name} is longer than ${max} characters`);
    return out;
  }
  function pick<T extends string>(value: unknown, of: readonly T[], fallback: T, name: string): T {
    if (value === undefined || value === null || value === "") return fallback;
    if (!of.includes(value as T)) throw refuse(`${name} must be one of ${of.join(", ")}`);
    return value as T;
  }
  function number(value: unknown, fallback: number, least: number, most: number, name: string): number {
    if (value === undefined || value === null || value === "") return fallback;
    const out = Number(value);
    if (!Number.isFinite(out) || out < least || out > most) throw refuse(`${name} must be ${least}..${most}`);
    return out;
  }
  function bot(value: unknown, name: string): string {
    const id = flat(value);
    if (!id || id === deps.hubBotId) return "";
    const found = deps.listBots().find((item) => item.id === id);
    if (!found) throw refuse(`${name}: no such bot ${id}`);
    return found.id;
  }

  /** Creates a department, or changes one. Left-out fields stay as they are. */
  function saveUnit(body: Record<string, unknown>): Record<string, unknown> {
    const now = iso(Date.now());
    const old = body.id === undefined ? null : unitOf(Number(body.id));
    if (body.id !== undefined && !old) throw new CompanyError(`unit ${body.id} not found`, 404, "not_found");
    const has = (key: string) => body[key] !== undefined;
    const roles = has("roles") ? Object.fromEntries(Object.entries((body.roles ?? {}) as Row).slice(0, 8).map(([role, id]) => [text(role, 20, "role", true), bot(id, `role ${role}`)])) : parse(old?.roles_json, {});
    const parent = has("parent_id") ? (body.parent_id === null ? null : Number(body.parent_id)) : old?.parent_id ?? null;
    let above = 0;
    for (let at = parent; at !== null; above += 1) {
      const over = unitOf(at);
      if (!over) throw refuse("parent_id not found");
      if (over.id === old?.id || above > 3) throw refuse("a unit cannot stand under itself, or more than four deep");
      at = over.parent_id;
    }
    const row = {
      parent_id: parent, name: has("name") || !old ? text(body.name, 60, "name", true) : old.name, goal: has("goal") ? text(body.goal, 300, "goal") : old?.goal ?? "",
      words: has("words") ? text(body.words, 600, "words") : old?.words ?? "", roles_json: JSON.stringify(roles), room_id: has("room_id") ? flat(body.room_id) || null : old?.room_id ?? null,
      status: pick(body.status, ["active", "paused", "closed"] as const, old?.status ?? "active", "status"), review_days: number(body.review_days, old?.review_days ?? 7, 1, 90, "review_days"),
    };
    const measures = has("measures") ? body.measures : [];
    if (!Array.isArray(measures) || measures.length > 12) throw refuse("measures must be a list of at most 12");
    const id = db.transaction(() => {
      const names = Object.keys(row) as Array<keyof typeof row>;
      const unitId = old ? old.id : Number(db.run(`INSERT INTO company_units (${names.join(", ")}, created_at, updated_at) VALUES (${names.map(() => "?").join(", ")}, ?, ?)`, [...names.map((name) => row[name]), now, now]).lastInsertRowid);
      if (old) db.run(`UPDATE company_units SET ${names.map((name) => `${name} = ?`).join(", ")}, updated_at = ?, version = version + 1 WHERE id = ?`, [...names.map((name) => row[name]), now, old.id]);
      for (const raw of measures as Row[]) saveMeasure(unitId, raw, now);
      return unitId;
    })();
    deps.onChange();
    return view().units.find((unit) => unit.id === id) ?? { id };
  }

  function saveMeasure(unitId: number, body: Row, now: string): void {
    const old = body?.id === undefined ? null : one<MeasureRow>("SELECT * FROM company_measures WHERE id = ? AND unit_id = ?", Number(body.id), unitId);
    if (body?.id !== undefined && !old) throw new CompanyError(`measure ${body.id} not found`, 404, "not_found");
    const has = (key: string) => body[key] !== undefined;
    const source = pick(body.source, SOURCES, old?.source ?? "bot", "source");
    const how = has("how") ? text(body.how, 300, "how") : old?.how ?? "";
    if (source === "hub" && !Object.hasOwn(deps.hubCounts, how)) throw refuse(`how must be one of ${Object.keys(deps.hubCounts).join(", ")}`);
    const row = {
      name: has("name") || !old ? text(body.name, 60, "measure name", true) : old.name, unit: has("unit") ? text(body.unit, 12, "unit") : old?.unit ?? "",
      kind: pick(body.kind, ["result", "activity"] as const, old?.kind ?? "result", "kind"), better: pick(body.better, ["up", "down"] as const, old?.better ?? "up", "better"),
      window: pick(body.window, WINDOWS, old?.window ?? "now", "window"), source, reader_bot_id: has("reader_bot_id") ? bot(body.reader_bot_id, "reader_bot_id") : old?.reader_bot_id ?? "", how,
      target: has("target") ? (body.target === null ? null : number(body.target, 0, -1e12, 1e12, "target")) : old?.target ?? null, target_by: has("target_by") ? text(body.target_by, 10, "target_by") : old?.target_by ?? "",
      target_state: pick(body.target_state, ["proposed", "confirmed"] as const, old?.target_state ?? "proposed", "target_state"),
      read_days: number(body.read_days, old?.read_days ?? 7, 1, 90, "read_days"), active: body.active === false ? 0 : 1,
    };
    // New targets are asked about anew, also after a no.
    if (row.target !== null && row.target_state === "proposed" && row.target !== old?.target) db.run("UPDATE company_units SET approval_id = NULL WHERE id = ? AND approval_id = -1", [unitId]);
    // Values of another kind are another measure. Mixing them would invent a change.
    if (old && (row.window !== old.window || row.source !== old.source) && readings(old.id).length) throw refuse("a measure with readings keeps its window and source; add a new one instead");
    const names = Object.keys(row) as Array<keyof typeof row>;
    if (old) db.run(`UPDATE company_measures SET ${names.map((name) => `${name} = ?`).join(", ")}, updated_at = ? WHERE id = ?`, [...names.map((name) => row[name]), now, old.id]);
    else db.run(`INSERT INTO company_measures (unit_id, ${names.join(", ")}, created_at, updated_at) VALUES (?, ${names.map(() => "?").join(", ")}, ?, ?)`, [unitId, ...names.map((name) => row[name]), now, now]);
  }

  /** A reading somebody brings in by hand, with where it stands. */
  function addReading(body: Record<string, unknown>, by: string): void {
    const measure = one<MeasureRow>("SELECT * FROM company_measures WHERE id = ?", Number(body.measure_id));
    if (!measure) throw new CompanyError(`measure ${body.measure_id} not found`, 404, "not_found");
    const value = body.value === null ? null : Number(body.value);
    const note = text(body.note, 200, "note", value === null);
    const at = body.read_at === undefined ? Date.now() : Date.parse(String(body.read_at));
    if (value !== null && !Number.isFinite(value)) throw refuse("value must be a number, or null with a note saying why it could not be read");
    if (!Number.isFinite(at) || at > Date.now() + 5 * MINUTE_MS) throw refuse("read_at must be a time that has passed");
    record(measure, { value, note, at: iso(at), ref: text(body.source_ref, 120, "source_ref", true), by });
    deps.onChange();
  }

  /** A round that was started by hand: work that exists already, with what it should move. */
  function startByHand(body: Record<string, unknown>): void {
    const unit = unitOf(Number(body.unit_id));
    if (!unit) throw new CompanyError(`unit ${body.unit_id} not found`, 404, "not_found");
    if (running_(unit.id)) throw new CompanyError("a round is running here", 409, "round_running");
    const known = new Map(measuresOf(unit.id).map((measure) => [measure.id, measure]));
    const bets = (Array.isArray(body.bets) ? body.bets as Row[] : []).slice(0, 6).map((raw): Bet => {
      const measure = known.get(Number(raw.measure_id));
      const taskId = Number(raw.task_id);
      const task = one("SELECT title, assignees_json FROM tasks WHERE id = ?", taskId);
      if (!measure || measure.kind !== "result" || !task) throw refuse("each bet needs a task and a result measure of this unit");
      return { kind: pick(raw.kind, ["research", "poc", "execute"] as const, "execute", "kind"), title: clip(task.title, 120), bot_id: String(parse<string[]>(task.assignees_json, [])[0] ?? ""), message: "",
        measure_id: measure.id, expect: number(raw.expect, 0, -1e12, 1e12, "expect"), done_when: text(raw.done_when, 200, "done_when", true), days: 7, task_id: taskId };
    });
    if (!bets.length) throw refuse("a round needs at least one bet");
    const review = Date.parse(String(body.review_at ?? ""));
    if (!Number.isFinite(review) || review <= Date.now()) throw refuse("review_at must be a coming time");
    open(unit, { situation: text(body.situation, 400, "situation"), because: text(body.because, 400, "because"), changed: text(body.changed, 400, "changed"), bets, reviewAt: iso(review), state: "running", evidence: [] });
    deps.onChange();
  }

  function open(unit: UnitRow, plan: { situation: string; because: string; changed: string; bets: Bet[]; reviewAt: string; state: "draft" | "running"; evidence: Evidence[] }): CycleRow {
    const now = iso(Date.now());
    const no = Number(one("SELECT COALESCE(MAX(no), 0) + 1 AS no FROM company_cycles WHERE unit_id = ? AND state != 'draft'", unit.id)!.no);
    const { lastInsertRowid } = db.run("INSERT INTO company_cycles (unit_id, no, state, started_at, review_at, situation, because, changed, bets_json, evidence_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
      [unit.id, no, plan.state, now, plan.reviewAt, plan.situation, plan.because, plan.changed, JSON.stringify(plan.bets), JSON.stringify(plan.evidence)]);
    return one<CycleRow>("SELECT * FROM company_cycles WHERE id = ?", Number(lastInsertRowid))!;
  }

  // -- Measure -------------------------------------------------------------

  const lastTry = (measure: MeasureRow): string => String(one("SELECT MAX(read_at) AS at FROM company_readings WHERE measure_id = ?", measure.id)?.at ?? "");

  /** Reads what the hub counts and asks the bots for the rest. True when nothing is outstanding. */
  function measure(unit: UnitRow, since: string): boolean {
    const old = measuresOf(unit.id).filter((item) => lastTry(item) < since);
    for (const item of old.filter((one_) => one_.source === "hub")) record(item, { value: deps.hubCounts[item.how]?.count() ?? null, note: deps.hubCounts[item.how] ? "" : "허브가 세지 않는 값", ref: `hub:${item.how}`, by: deps.hubBotId });
    const waiting = all<AskRow>("SELECT * FROM company_asks WHERE unit_id = ? AND state = 'waiting'", unit.id);
    const asked = new Set(waiting.flatMap((ask) => parse<number[]>(ask.measure_ids_json, [])));
    const byBot = new Map<string, MeasureRow[]>();
    for (const item of old.filter((one_) => one_.source !== "hub" && !asked.has(one_.id))) {
      const reader = item.reader_bot_id || String(parse<Row>(unit.roles_json, {}).evaluation || parse<Row>(unit.roles_json, {}).lead || "");
      if (!reader) record(item, { value: null, note: "재는 봇이 정해지지 않음", ref: "", by: deps.hubBotId });
      else byBot.set(reader, [...(byBot.get(reader) ?? []), item]);
    }
    let open_ = waiting.length;
    for (const [botId, items] of byBot) {
      const id = deps.sendToBot(botId, question(unit, items));
      if (id === null) for (const item of items) record(item, { value: null, note: `${who(botId)}에게 물을 수 없음`, ref: "", by: deps.hubBotId });
      else {
        db.run("INSERT INTO company_asks (unit_id, bot_id, measure_ids_json, message_ids_json, asked_at) VALUES (?, ?, ?, ?, ?)", [unit.id, botId, JSON.stringify(items.map((item) => item.id)), JSON.stringify([id]), iso(Date.now())]);
        open_ += 1;
      }
    }
    return open_ === 0;
  }

  const question = (unit: UnitRow, items: MeasureRow[]): string => [
    `${COMPANY_MESSAGE_PREFIX} ${unit.name}`, "아래 지표를 지금 재서 이 글에 답글로 적어 주세요. 읽기만 하고 발행, 게시, 설정 변경은 하지 마세요.",
    ...items.map((item) => `- 지표 ${item.id}: ${item.name}${item.unit ? ` (${item.unit}${item.window === "total" ? ", 지금까지 모두 더한 값" : item.window === "now" ? "" : `, 최근 ${item.window === "day" ? "하루" : item.window}`})` : ""}${item.how ? `. 재는 곳: ${item.how}` : ""}`),
    `지표마다 한 줄씩 "지표 ${items[0]!.id} = 숫자 (잰 시각, 본 곳)"으로 적고, 못 재면 "지표 ${items[0]!.id} = 못 읽음 (이유)"로 적어 주세요. 지난 값을 옮기거나 짐작하지 말아 주세요.`,
  ].join("\n");

  /** Takes in what the readers answered. */
  async function takeAnswers(nowMs: number): Promise<void> {
    for (const ask of all<AskRow>("SELECT * FROM company_asks WHERE state = 'waiting'")) {
      const ids = parse<number[]>(ask.message_ids_json, []);
      const wanted = parse<number[]>(ask.measure_ids_json, []).map((id) => one<MeasureRow>("SELECT * FROM company_measures WHERE id = ?", id)).filter((item): item is MeasureRow => item !== null);
      const said_ = all("SELECT id, text, sent_at FROM messages WHERE from_id = ? AND id > ? AND COALESCE(from_kind, '') != 'system' AND (reply_to_id IN (SELECT value FROM json_each(?)) OR text LIKE '%지표%=%') ORDER BY id LIMIT 12", ask.bot_id, ids[0] ?? 0, JSON.stringify(ids));
      const found = new Map<number, { value: number | null; note: string; ref: string; at: string }>();
      for (const row of said_) for (const item of wanted) {
        const reading = readingIn(String(row.text ?? ""), item.id);
        if (reading) found.set(item.id, { ...reading, ref: `message:${row.id}`, at: row.sent_at });
      }
      const settled = said_.length > 0 && Date.parse(said_.at(-1)!.sent_at) < nowMs - SETTLE_MS;
      const missing = wanted.filter((item) => !found.has(item.id));
      if (missing.length && settled) for (const [id, reading] of await loosely(missing, said_)) found.set(id, reading);
      const quietFor = nowMs - Date.parse(ask.asked_at);
      const over = quietFor > GIVE_UP_MS;
      if (wanted.some((item) => !found.has(item.id)) && !over) {
        if (ask.tries === 1 && quietFor > ASK_AGAIN_MS && (settled || !said_.length)) {
          if (!said_.length) deps.reconnect(ask.bot_id);
          const unit = unitOf(ask.unit_id);
          const again = unit && deps.sendToBot(ask.bot_id, question(unit, wanted.filter((item) => !found.has(item.id))));
          db.run("UPDATE company_asks SET tries = 2, message_ids_json = ? WHERE id = ?", [JSON.stringify([...ids, ...(again ? [again] : [])]), ask.id]);
        }
        continue;
      }
      db.transaction(() => {
        for (const item of wanted) {
          const reading = found.get(item.id);
          record(item, reading ? { ...reading, by: ask.bot_id } : { value: null, note: said_.length ? "답에 이 지표가 없음" : `${who(ask.bot_id)}이(가) 하루 동안 답하지 않음`, by: deps.hubBotId });
        }
        db.run("UPDATE company_asks SET state = 'done' WHERE id = ?", [ask.id]);
      })();
      deps.onChange();
    }
  }

  /** An answer in the bot's own words: HubBot finds the numbers, and code checks that they stand there. */
  async function loosely(items: MeasureRow[], said_: Row[]): Promise<Map<number, { value: number | null; note: string; ref: string; at: string }>> {
    const out = new Map<number, { value: number | null; note: string; ref: string; at: string }>();
    const answer = await deps.ask("company_measure", JSON.stringify({ measures: items.map((item) => ({ id: item.id, name: item.name, unit: item.unit, window: item.window })), answers: said_.map((row) => ({ message: row.id, text: clip(row.text, 3000) })) })).catch(() => null);
    const rows = answer ? parse<{ readings?: Row[] }>(answer.text.slice(answer.text.indexOf("{"), answer.text.lastIndexOf("}") + 1), {}).readings : null;
    for (const row of Array.isArray(rows) ? rows : []) {
      const from = said_.find((item) => item.id === row?.message);
      const quote = flat(row?.quote);
      if (!from || !items.some((item) => item.id === row.id) || quote.length < 2 || !flat(from.text).includes(quote)) continue;
      const stands = typeof row.value === "number" && [...quote.replace(/(?<=\d),(?=\d{3})/g, "").matchAll(/(?<![\d.])[-+]?\d+(?:\.\d+)?(?!\s*[만천억]|[\d.]*\d|[kKmM]\b)/g)].some((match) => Number(match[0]) === row.value);
      if (stands || row.value === null) out.set(row.id, { value: row.value, note: quote.slice(0, 200), ref: `message:${from.id}`, at: from.sent_at });
    }
    return out;
  }

  // -- Judge ---------------------------------------------------------------

  /** What each piece of work did to its measure. Plain arithmetic. */
  function weigh(cycle: CycleRow): Bet[] {
    return betsOf(cycle).map((bet) => {
      const measure = one<MeasureRow>("SELECT * FROM company_measures WHERE id = ?", bet.measure_id);
      if (!measure || bet.outcome === "dropped") return bet;
      const before = standing(measure, cycle.started_at).value;
      const after = standing(measure, iso(Date.now()), cycle.started_at).value;
      const status = bet.task_id ? String(one("SELECT status FROM tasks WHERE id = ?", bet.task_id)?.status ?? "") : "";
      const way = measure.better === "down" ? -1 : 1;
      const change = before === null || after === null ? null : (after - before) * way;
      const outcome: Outcome = bet.held || !["done", "review"].includes(status) ? "not_done" : change === null ? "unread" : change < 0 ? "worse" : change > 0 && change >= Math.abs(bet.expect) * MOVED_SHARE ? "moved" : "flat";
      return { ...bet, before, after, outcome };
    });
  }

  const betLine = (bet: Bet): string => {
    const measure = one<MeasureRow>("SELECT * FROM company_measures WHERE id = ?", bet.measure_id);
    return `${bet.task_id ? `task:${bet.task_id} ` : ""}[${BET_LABEL[bet.kind]}] ${bet.title} (${who(bet.bot_id)}): "${measure?.name ?? ""}" ${bet.expect > 0 ? "+" : ""}${bet.expect} 기대${bet.outcome ? `, 결과 ${OUTCOME_LABEL[bet.outcome]}${measure && bet.before !== undefined ? ` (${said(measure, bet.before ?? null)} → ${said(measure, bet.after ?? null)})` : ""}` : ""}`;
  };
  const measureLine = (measure: MeasureRow): string => {
    const known = readings(measure.id).slice(-8);
    const stand = standing(measure);
    return `지표 ${measure.id} "${measure.name}" (${measure.kind === "result" ? "결과" : "활동"}, ${measure.better === "up" ? "높을수록" : "낮을수록"} 좋음${measure.source === "hub" ? ", 허브가 셈" : `, 재는 봇 ${who(measure.reader_bot_id)}`}): 지금 ${said(measure, stand.value)}`
      + `${measure.target !== null ? `, 목표 ${measure.target.toLocaleString("en-US")}${unitLabel(measure)}${measure.target_by ? ` (${measure.target_by}까지)` : ""}${measure.target_state === "proposed" ? " 아직 제안" : ""}` : ", 목표값 없음"}`
      + `. 잰 값: ${known.map((row) => `${day(row.read_at)} ${row.value ?? `못 읽음(${row.note})`}`).join(", ") || "아직 없음"}`;
  };
  function setting(unit: UnitRow): string[] {
    const over: string[] = [];
    for (let at = unit.parent_id === null ? null : unitOf(unit.parent_id); at; at = at.parent_id === null ? null : unitOf(at.parent_id)) over.push(`${at.name}: ${at.goal}`);
    return [
      `지금 ${day(iso(Date.now()))} (${deps.timeZone()})`, over.length ? `[회사가 가려는 곳]\n${over.reverse().join("\n")}` : "",
      `[이 부서] ${unit.name}\n목표: ${unit.goal || "적힌 것이 없음"}${unit.words ? `\n대표님 말씀: ${unit.words}` : ""}`, `[지표]\n${measuresOf(unit.id).map(measureLine).join("\n")}`,
    ].filter(Boolean);
  }
  const past = (unit: UnitRow, limit: number): string => cyclesOf(unit.id, limit).filter((cycle) => cycle.state === "done").reverse()
    .map((cycle) => [`${cycle.no}회차 (${day(cycle.started_at)}~${day(cycle.done_at)}), 판단 ${cycle.verdict}`, ...betsOf(cycle).map(betLine), `배운 것: ${cycle.learned}`].join("\n")).join("\n\n");
  /** Lines the code itself wrote are grounds too: they hold the numbers. */
  const grounds = (lines: string[]): ReadLine[] => lines.flatMap((block) => block.split("\n")).map((line) => ({ text: flat(line), at: "" })).filter((line) => line.text);

  async function talkAbout(unit: UnitRow, step: "judge" | "plan", parts: string[], read: ReadLine[]) {
    const talk = await deps.talk({ read: `company_${step}_read`, last: `company_${step}`, finish: step, tokensLeft: TALK_TOKENS, maxMs: TALK_MS }, () => parts.join("\n\n"), read);
    db.run("INSERT INTO company_talks (unit_id, step, at, tokens, error) VALUES (?, ?, ?, ?, ?)", [unit.id, step, iso(Date.now()), talk.input + talk.output, talk.error ?? ""]);
    return talk;
  }

  async function judge(unit: UnitRow, cycle: CycleRow): Promise<boolean> {
    const bets = weigh(cycle);
    const parts = [...setting(unit), `[이번 회차] ${cycle.no}회차, ${day(cycle.started_at)} 시작\n상황: ${cycle.situation}\n왜 이렇게 했나: ${cycle.because}`, `[코드가 센 결과]\n${bets.map(betLine).join("\n") || "한 일이 없음"}`, past(unit, 4) ? `[지난 회차]\n${past(unit, 4)}` : ""].filter(Boolean);
    const read = grounds(parts);
    const talk = await talkAbout(unit, "judge", parts, read);
    const verdict = talk.args?.verdict;
    const learned = clip(talk.args?.learned, 400);
    if ((verdict !== "keep" && verdict !== "change" && verdict !== "stop") || !learned) return false;
    const evidence = groundedEvidence(talk.args?.evidence, read);
    db.run("UPDATE company_cycles SET state = 'done', done_at = ?, verdict = ?, learned = ?, bets_json = ?, evidence_json = ? WHERE id = ? AND state = 'running'",
      // Nothing moved and nothing went on: then there is nothing to keep.
      [iso(Date.now()), verdict === "keep" && !bets.some((bet) => bet.outcome === "moved" || bet.outcome === "unread" || bet.outcome === "not_done") ? "change" : verdict,
        evidence.length ? learned : `${learned} (짐작: 기록에서 확인하지 못함)`, JSON.stringify(bets), JSON.stringify(evidence), cycle.id]);
    askAboutTrouble(unit);
    deps.onChange();
    return true;
  }

  /** What only the owner can settle: a number nobody can read, or a direction that keeps failing. */
  function askAboutTrouble(unit: UnitRow): void {
    for (const measure of measuresOf(unit.id).filter((item) => item.kind === "result")) {
      const last = readings(measure.id).slice(-UNREAD_TO_ASK);
      if (last.length < UNREAD_TO_ASK || last.some((row) => row.value !== null)) continue;
      deps.queueBriefing({ key: `unread:${measure.id}`, decision: true, title: `${unit.name}의 "${measure.name}"을(를) 재지 못함`, summary: `${UNREAD_TO_ASK}번 이어서 못 쟀습니다(${last.at(-1)!.note}). 볼 수 있게 연결해 주실까요, 아니면 잴 수 있는 다른 지표로 바꿀까요?` });
    }
    const done = cyclesOf(unit.id, STUCK_ROUNDS).filter((cycle) => cycle.state === "done");
    if (done.length === STUCK_ROUNDS && done.every((cycle) => { const bets = betsOf(cycle); return bets.some((bet) => bet.outcome === "flat" || bet.outcome === "worse") && !bets.some((bet) => bet.outcome === "moved"); })) {
      deps.queueBriefing({ key: `stuck:${unit.id}:${done[0]!.no}`, decision: true, title: `${unit.name}: ${STUCK_ROUNDS}회차 동안 결과가 움직이지 않음`, summary: `배운 것: ${clip(done[0]!.learned, 200)} 방향이나 목표를 바꿀까요?` });
    }
  }

  // -- Plan ----------------------------------------------------------------

  /** Keeps only work that names a result it should move, by how much, and a bot that HubBot looked at. */
  function betsIn(unit: UnitRow, raw: unknown, botsRead: Set<string>, evidence: Evidence[]): Bet[] {
    const bots = new Map(deps.listBots().filter((item) => !item.outside).map((item) => [item.id, item]));
    const results = new Map(measuresOf(unit.id).filter((item) => item.kind === "result").map((item) => [item.id, item]));
    return (Array.isArray(raw) ? raw as Row[] : []).flatMap((item): Bet[] => {
      const measure = results.get(Number(item?.measure_id));
      const expect = Number(item?.expect);
      const title = clip(item?.title, 100), message = clip(item?.message, 900), doneWhen = clip(item?.done_when, 200);
      if (!measure || !bots.has(item.bot_id) || !botsRead.has(item.bot_id) || !Number.isFinite(expect) || !title || message.length < 10 || !doneWhen) return [];
      const asked = item.kind === "research" || item.kind === "poc" ? item.kind as BetKind : "execute";
      // Without a record behind the plan it is a guess, and a guess is tried small.
      const kind: BetKind = asked === "execute" && !evidence.length ? "poc" : asked;
      if (kind !== "research" && (expect === 0 || expect > 0 !== (measure.better === "up"))) return [];
      return [{ kind, title, bot_id: item.bot_id, message, measure_id: measure.id, expect: round(expect), done_when: doneWhen, days: Math.min(unit.review_days, Math.max(1, Math.round(Number(item.days)) || 3)) }];
    }).slice(0, MAX_BETS);
  }

  async function plan(unit: UnitRow): Promise<boolean> {
    const last = cyclesOf(unit.id, 1)[0] ?? null;
    const open_ = all("SELECT id, title, assignees_json FROM tasks WHERE status IN ('queued', 'in_progress') ORDER BY id DESC LIMIT 60").map((task) => `task:${task.id} ${clip(task.title, 70)} (${parse<string[]>(task.assignees_json, []).map(who).join(", ")})`);
    const parts = [...setting(unit), past(unit, 4) ? `[지난 회차]\n${past(unit, 4)}` : "[지난 회차]\n없음. 이번이 첫 회차임", `[지금 열린 업무]\n${open_.join("\n") || "없음"}`, `[봇]\n${deps.botLines().join("\n")}`,
      `[이번 회차] 평가까지 ${unit.review_days}일. 일은 많아야 ${MAX_BETS}개.${last?.verdict === "change" ? " 지난 판단이 change이므로 방법이 달라져야 함" : last?.verdict === "stop" ? " 지난 판단이 stop이므로 하던 방법은 그만두고 다른 길을 찾아야 함" : ""}`];
    const read = grounds(parts);
    const talk = await talkAbout(unit, "plan", parts, read);
    if (!talk.args) return false;
    const evidence = groundedEvidence(talk.args.evidence, read);
    const bets = betsIn(unit, talk.args.bets, talk.botsRead, evidence);
    const changed = clip(talk.args.changed, 400);
    if (!bets.length || (last && last.verdict !== "keep" && !changed)) return false;
    const act = deps.mode === "act" && deps.mayAct();
    // Judged before anything is written, so that a round never starts half.
    for (const bet of act ? bets : []) {
      const clear = await deps.mayGoAhead(`${unit.name} 목표를 위한 일: ${bet.title}`, `${bet.message}\n끝난 기준: ${bet.done_when}`);
      if (clear === null) return false;
      if (!clear) bet.held = true;
    }
    const cycle = open(unit, { situation: clip(talk.args.situation, 400), because: clip(talk.args.because, 400), changed, bets, evidence, state: act ? "running" : "draft",
      reviewAt: iso(Date.now() + unit.review_days * DAY_MS) });
    if (act) carryOut(unit, cycle);
    deps.onChange();
    return true;
  }

  /** Turns what is free to go into tasks, and puts the rest on one card. */
  function carryOut(unit: UnitRow, cycle: CycleRow): void {
    const bets = betsOf(cycle);
    for (const bet of bets) {
      if (bet.held || bet.task_id || bet.outcome === "dropped") continue;
      const measure = one<MeasureRow>("SELECT * FROM company_measures WHERE id = ?", bet.measure_id)!;
      const why = `${unit.name} 목표: ${unit.goal}. "${measure.name}"을(를) ${bet.expect > 0 ? "+" : ""}${bet.expect}${unitLabel(measure)} 움직이기 위한 일`;
      const id = deps.createTask({
        title: bet.title, botId: bet.bot_id, theme: unit.name, why, roomId: unit.room_id, startAt: iso(Date.now() + 5 * MINUTE_MS), dueAt: iso(Date.now() + bet.days * DAY_MS),
        description: `${bet.message}\n\n[왜] ${why}\n[끝난 기준] ${bet.done_when}\n[지킬 것] 돈, 삭제, 외부 발송·발행, 배포, 비밀값이 필요하면 지금까지처럼 대표님 승인을 먼저 받아 주세요. 끝나면 한 일이 아니라 결과를 숫자로 적어 주세요.`,
      });
      if (id !== null) bet.task_id = id;
      saveBets(cycle, bets);
    }
    const held = bets.filter((bet) => bet.held && bet.outcome !== "dropped");
    const proposed = measuresOf(unit.id).filter((measure) => measure.kind === "result" && measure.target !== null && measure.target_state === "proposed");
    if (cycle.approval_id === null && held.length) {
      const id = deps.askPerson({ title: `${unit.name} ${cycle.no}회차: 이 일을 시작할까요?`, summary: [`상황: ${cycle.situation}`, ...held.map((bet, index) => `${index + 1}. ${betLine(bet)}\n   ${clip(bet.message, 240)}`)].join("\n") });
      if (id !== null) db.run("UPDATE company_cycles SET approval_id = ? WHERE id = ?", [id, cycle.id]);
    }
    if (unit.approval_id === null && proposed.length) {
      const id = deps.askPerson({ title: `${unit.name} 목표값을 이렇게 정할까요?`, summary: [`목표: ${unit.goal}`, ...proposed.map((measure) => `- ${measure.name}: 지금 ${said(measure, standing(measure).value)} → ${said(measure, measure.target)}${measure.target_by ? ` (${measure.target_by}까지)` : ""}`)].join("\n") });
      if (id !== null) db.run("UPDATE company_units SET approval_id = ? WHERE id = ?", [id, unit.id]);
    }
    deps.queueBriefing({ key: `round:${unit.id}`, decision: false, title: `${unit.name} ${cycle.no}회차`, summary: roundLine(unit, cycle) });
  }

  function roundLine(unit: UnitRow, cycle: CycleRow): string {
    const before = all<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'done' AND no < ? ORDER BY no DESC LIMIT 1", unit.id, cycle.no)[0];
    return clip([before ? `지난 회차에서 배운 것: ${before.learned}` : "", cycle.changed ? `바꾼 것: ${cycle.changed}` : `상황: ${cycle.situation}`, `이번에 할 일: ${betsOf(cycle).map((bet) => bet.title).join(", ")}`, `평가 ${day(cycle.review_at)}`].filter(Boolean).join(" / "), 580);
  }

  /** What the owner said on the cards. */
  function takeDecisions(unit: UnitRow, cycle: CycleRow | null): void {
    const answer = (id: number | null) => { const row = id === null ? null : deps.approval(id); return !row || row.status === "pending" ? null : row; };
    const targets = answer(unit.approval_id);
    if (targets) {
      if (targets.status === "approved") db.run("UPDATE company_measures SET target_state = 'confirmed', updated_at = ? WHERE unit_id = ? AND target IS NOT NULL", [iso(Date.now()), unit.id]);
      // Not agreed: the targets stay proposals. The next change to them asks again.
      db.run("UPDATE company_units SET approval_id = ? WHERE id = ?", [targets.status === "approved" ? null : -1, unit.id]);
    }
    const work = cycle && betsOf(cycle).some((bet) => bet.held) ? answer(cycle.approval_id) : null;
    if (cycle && work) {
      // "Changed" comes with the owner's own words. The bots get those, not HubBot's guess at them.
      const yes = work.status === "approved" || work.status === "revised";
      saveBets(cycle, betsOf(cycle).map((bet) => !bet.held ? bet : yes ? { ...bet, held: false, message: work.note ? `${bet.message}\n대표님 말씀: ${clip(work.note, 300)}` : bet.message } : { ...bet, held: false, outcome: "dropped" }));
      if (yes) carryOut(unit, cycle);
    }
  }

  // -- The round -----------------------------------------------------------

  const spent = (): number => Number(one("SELECT COALESCE(SUM(tokens), 0) AS n FROM company_talks WHERE at > ?", iso(Date.now() - 7 * DAY_MS))!.n);

  function due(cycle: CycleRow, nowMs: number): boolean {
    if (cycle.review_at <= iso(nowMs)) return true;
    const ids = betsOf(cycle).map((bet) => bet.outcome === "dropped" ? 0 : bet.task_id ?? -1);
    if (Date.parse(cycle.started_at) > nowMs - EARLY_MS) return false;
    return ids.every((id) => id === 0 || (id > 0 && String(one("SELECT status FROM tasks WHERE id = ?", id)?.status ?? "done") === "done"));
  }

  /** The next step of one department. Returns false when an answer of HubBot's was no use. */
  async function step(unit: UnitRow, nowMs: number): Promise<boolean> {
    let cycle = running_(unit.id);
    takeDecisions(unit, cycle);
    if (!measuresOf(unit.id).some((measure) => measure.kind === "result")) return true;
    if (cycle) {
      // Work that could not be handed out the first time.
      if (deps.mode === "act" && deps.mayAct() && betsOf(cycle).some((bet) => !bet.task_id && !bet.held && bet.outcome !== "dropped")) carryOut(unit, cycle);
      const close = due(cycle, nowMs);
      const ready = measure(unit, close ? iso(Math.max(Date.parse(cycle.started_at), Math.min(Date.parse(cycle.review_at), nowMs) - 12 * HOUR_MS)) : iso(nowMs - Math.min(...measuresOf(unit.id).map((item) => item.read_days)) * DAY_MS));
      if (!close || !ready) return true;
      if (spent() >= deps.settings.tokensPerWeek) return true;
      if (!(await judge(unit, cycle))) return false;
      cycle = null;
    }
    const draft = one("SELECT MAX(started_at) AS at FROM company_cycles WHERE unit_id = ? AND state = 'draft'", unit.id)?.at;
    if (draft && draft > iso(nowMs - unit.review_days * DAY_MS) && !(deps.mode === "act" && deps.mayAct())) return true;
    if (!measure(unit, iso(nowMs - FRESH_MS)) || spent() >= deps.settings.tokensPerWeek) return true;
    return await plan(unit);
  }

  async function tick(): Promise<void> {
    if (running || deps.mode === "off" || !deps.isReady()) return;
    running = true;
    try {
      const nowMs = Date.now();
      await takeAnswers(nowMs);
      for (const unit of units().filter((item) => item.status === "active")) {
        const pause = rest.get(unit.id);
        if (pause && pause.until > nowMs) continue;
        let ok = false;
        try {
          ok = await step(unit, nowMs);
        } catch (error) {
          console.warn(`[company] ${unit.name}: ${error instanceof Error ? error.message : String(error)}`);
        }
        if (ok) rest.delete(unit.id);
        else {
          const failures = (pause?.failures ?? 0) + 1;
          rest.set(unit.id, { until: Date.now() + (failures >= MAX_FAILURES ? DAY_MS : RETRY_MS * failures), failures: failures % MAX_FAILURES });
          if (failures >= MAX_FAILURES) deps.queueBriefing({ key: `planning:${unit.id}`, decision: false, title: `${unit.name}: 다음 계획을 세우지 못함`, summary: "허브봇이 여러 번 해 봤지만 쓸 수 있는 평가나 계획이 나오지 않았습니다. 하루 뒤 다시 합니다." });
        }
      }
    } finally {
      running = false;
    }
  }

  // -- Views ---------------------------------------------------------------

  function cycleView(cycle: CycleRow | undefined | null): Record<string, unknown> | null {
    if (!cycle) return null;
    const { bets_json: _bets, evidence_json, approval_id: _approval, ...plain } = cycle;
    const bets = cycle.state === "running" ? weigh(cycle).map((bet) => ({ ...bet, outcome: bet.outcome === "dropped" ? bet.outcome : undefined })) : betsOf(cycle);
    return { ...plain, evidence: parse(evidence_json, []), bets: bets.map((bet) => ({ ...bet, bot: who(bet.bot_id), kind_label: BET_LABEL[bet.kind], outcome_label: bet.outcome ? OUTCOME_LABEL[bet.outcome] : "",
      task_status: bet.task_id ? one("SELECT status FROM tasks WHERE id = ?", bet.task_id)?.status ?? null : null })) };
  }

  /** The whole company as data: what the page, the report and HubBot all read. */
  function view() {
    return {
      mode: deps.mode, tokens_7d: spent(), bots: deps.listBots().map(({ id, name }) => ({ id, name })), hub_counts: Object.entries(deps.hubCounts).map(([name, item]) => ({ name, label: item.label })),
      units: units().map((unit) => {
        const { roles_json, approval_id: _approval, ...plain } = unit;
        const roles = parse<Record<string, string>>(roles_json, {});
        const cycles = cyclesOf(unit.id, 13);
        return {
          ...plain, roles: Object.entries(roles).map(([role, id]) => ({ role, bot_id: id || deps.hubBotId, bot: who(id) })),
          measures: measuresOf(unit.id).map((measure) => {
            const known = readings(measure.id);
            const cycle = cycles.find((item) => item.state === "running");
            const { active: _active, ...rest_ } = measure;
            return {
              ...rest_, unit_label: unitLabel(measure), reader: measure.source === "hub" ? "허브" : who(measure.reader_bot_id), now: standing(measure), before: cycle ? standing(measure, cycle.started_at) : null,
              // Whoever does the work also reads its result. Worth knowing when the number is judged.
              self_read: Boolean(measure.reader_bot_id) && cycles.slice(0, 1).some((item) => betsOf(item).some((bet) => bet.bot_id === measure.reader_bot_id)),
              readings: known.slice(-30).map(({ value, note, read_at, source_ref }) => ({ value, note, read_at, source_ref })),
            };
          }),
          cycle: cycleView(cycles.find((item) => item.state === "running")), draft: cycleView(one<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'draft' ORDER BY id DESC LIMIT 1", unit.id)),
          past: cycles.filter((item) => item.state === "done").map(cycleView),
        };
      }),
    };
  }

  /** The few lines HubBot always has at hand, so that a goal is never something it has to remember. */
  function brief(): string[] {
    return units().filter((unit) => unit.status === "active").map((unit) => {
      const cycle = running_(unit.id);
      return clip([`${unit.name}${unit.goal ? `: ${unit.goal}` : ""}`, ...measuresOf(unit.id).filter((measure) => measure.kind === "result").map((measure) => `${measure.name} ${said(measure, standing(measure).value)}${measure.target !== null ? ` → 목표 ${said(measure, measure.target)}` : ""}`),
        cycle ? `${cycle.no}회차 진행 중(${betsOf(cycle).map((bet) => bet.title).join(", ")}), 평가 ${day(cycle.review_at)}` : ""].filter(Boolean).join(" | "), 420);
    });
  }

  function start(): void {
    if (timer || deps.mode === "off" || deps.settings.tickMs <= 0) return;
    timer = setInterval(() => { void tick(); }, deps.settings.tickMs);
    (timer as { unref?: () => void }).unref?.();
  }
  function stop(): void {
    if (timer) clearInterval(timer);
    timer = null;
  }

  return { view, brief, goalOf, saveUnit, addReading, startByHand, tick, start, stop };
}
