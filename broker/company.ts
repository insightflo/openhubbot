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
import { readingIn, standsIn } from "./company_numbers";
import { groundedEvidence, type CaseBot, type CaseStep, type Evidence, type OrgCases, type ReadLine } from "./org_cases";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

export const COMPANY_MESSAGE_PREFIX = "[실적 재기]";

const MAX_BETS = 3;
/** One talk of HubBot's about one department. */
const TALK_TOKENS = 250_000;
const TALK_MS = 10 * MINUTE_MS;
const CALL_MS = 4 * MINUTE_MS;
/** New plans stop at the weekly share of tokens. A round that has run is still read and judged a little beyond it. */
const REVIEW_SHARE = 1.25;
/** A written plan this old no longer fits how things stand, and is made anew. */
const DRAFT_MS = 2 * DAY_MS;
/** Work whose result shows later than this belongs to no plan. */
const LATE_MS = 200 * DAY_MS;
/** How long a result that was due stays in view for the next plan. */
const AWAITED_MS = 21 * DAY_MS;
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
/** Half of what was expected counts as moved, and as much the other way as worse. Less than that is noise. */
const MOVED_SHARE = 0.5;
/** A task or a card that could not be made is tried this often. */
const MAX_TRIES = 3;
const UNREAD_TO_ASK = 2;
const STUCK_ROUNDS = 2;

const BET_LABEL: Record<BetKind, string> = { research: "알아보기", poc: "작게 해 보기", execute: "실행" };
const OUTCOME_LABEL: Record<Outcome, string> = { moved: "움직임", flat: "그대로", worse: "나빠짐", unread: "못 잼", not_done: "일이 안 끝남", answered: "알아봄", dropped: "하지 않기로 함" };

export type CompanyMode = "off" | "record" | "act";
export type BetKind = "research" | "poc" | "execute";
export type Outcome = "moved" | "flat" | "worse" | "unread" | "not_done" | "answered" | "dropped";
/** `now`: how much there is. `total`: a counter that only grows, judged by its pace per week. `7d`, `28d`, `day`: over that long. */
export const WINDOWS = ["now", "total", "day", "7d", "28d"] as const;
export type Window = (typeof WINDOWS)[number];
/** Where a number comes from. Two sources of the same thing often differ, so they are never compared. */
export const SOURCES = ["public", "admin", "bot", "hub"] as const;
export type Source = (typeof SOURCES)[number];

export const UNIT_KINDS = ["business", "org", "unit"] as const;
export type UnitKind = (typeof UNIT_KINDS)[number];

export interface UnitRow {
  id: number; parent_id: number | null; name: string; unit_kind: UnitKind; goal: string; words: string; roles_json: string; room_id: string | null;
  status: "active" | "paused" | "closed"; review_days: number; created_at: string; updated_at: string; version: number;
}
export interface MeasureRow {
  id: number; unit_id: number; name: string; unit: string; kind: "result" | "activity"; better: "up" | "down"; window: Window; source: Source;
  reader_bot_id: string; how: string; target: number | null; target_by: string; target_state: "proposed" | "confirmed" | "declined"; read_days: number; active: number;
}
export interface ReadingRow { id: number; measure_id: number; value: number | null; note: string; read_at: string; source_ref: string; by_id: string }
export interface Bet {
  kind: BetKind; title: string; bot_id: string; message: string; measure_id: number;
  /** By how much the measure should change, in its own unit. Always towards the goal. */
  expect: number; done_when: string; days: number;
  /** For work that cannot move its result within the round, like entering a contest: the day the result shows. */
  shows_by?: string;
  task_id?: number;
  /** Waits for the owner's yes on the round's card. */
  held?: boolean;
  /** The owner said yes to this very piece of work. */
  approved?: boolean;
  /** How often it could not be handed out. */
  tries?: number;
  /** The bot's own words that it is finished, for work whose task is still open. */
  finished?: { quote: string; ref: string; by: string };
  outcome?: Outcome; before?: number | null; after?: number | null;
}
export interface CycleRow {
  id: number; unit_id: number; no: number; state: "draft" | "running" | "done"; started_at: string; review_at: string; situation: string; because: string; changed: string;
  bets_json: string; learned: string; verdict: "" | "keep" | "change" | "stop"; evidence_json: string; card_json: string; done_at: string;
}
/** The one card of a round: exactly what the owner saw on it, so that a yes never covers more. */
interface Card { id: number | null; title: string; bets: string[]; targets: Array<{ id: number; target: number; by: string }>; tries: number; answered: boolean }
interface AskRow { id: number; unit_id: number; bot_id: string; measure_ids_json: string; message_ids_json: string; asked_at: string; tries: number; seen_id: number; state: "waiting" | "done" }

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
  /** Takes back a card nobody answered. */
  withdraw: (id: number) => void;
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
/** The first `{...}` of an answer that parses, whatever stands around it. */
function jsonIn(text: string): Row {
  const from = text.indexOf("{");
  for (let to = text.lastIndexOf("}"); from >= 0 && to > from; to = text.lastIndexOf("}", to - 1)) {
    const found = parse<Row | null>(text.slice(from, to + 1), null);
    if (found) return found;
  }
  return {};
}
/** One hub per database today. Everything hangs off a department, so that is where the hub is checked. */
const HUB = "default";
const PLACE = `hub_id TEXT NOT NULL DEFAULT '${HUB}'`;

export function ensureCompanySchema(db: Database): void {
  db.run(`CREATE TABLE IF NOT EXISTS company_units (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, parent_id INTEGER, name TEXT NOT NULL, unit_kind TEXT NOT NULL DEFAULT 'unit', goal TEXT NOT NULL DEFAULT '', words TEXT NOT NULL DEFAULT '',
    roles_json TEXT NOT NULL DEFAULT '{}', room_id TEXT, status TEXT NOT NULL DEFAULT 'active', review_days INTEGER NOT NULL DEFAULT 7,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)`);
  if (!(db.query("PRAGMA table_info(company_units)").all() as Array<{ name: string }>).some((c) => c.name === "unit_kind")) {
    db.run("ALTER TABLE company_units ADD COLUMN unit_kind TEXT NOT NULL DEFAULT 'unit'");
  }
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
    verdict TEXT NOT NULL DEFAULT '', evidence_json TEXT NOT NULL DEFAULT '[]', card_json TEXT NOT NULL DEFAULT '', done_at TEXT NOT NULL DEFAULT '')`);
  db.run(`CREATE TABLE IF NOT EXISTS company_asks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, unit_id INTEGER NOT NULL, bot_id TEXT NOT NULL, measure_ids_json TEXT NOT NULL, message_ids_json TEXT NOT NULL,
    asked_at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 1, seen_id INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'waiting')`);
  // Every talk, useful or not: what the weekly share of tokens is counted from.
  db.run(`CREATE TABLE IF NOT EXISTS company_talks (id INTEGER PRIMARY KEY AUTOINCREMENT, ${PLACE}, unit_id INTEGER NOT NULL, step TEXT NOT NULL, at TEXT NOT NULL, tokens INTEGER NOT NULL, error TEXT NOT NULL DEFAULT '')`);
  db.run("CREATE INDEX IF NOT EXISTS idx_company_units ON company_units(hub_id, status)");
  db.run("CREATE INDEX IF NOT EXISTS idx_company_asks ON company_asks(hub_id, state)");
  db.run("CREATE INDEX IF NOT EXISTS idx_company_talks ON company_talks(hub_id, at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_company_readings ON company_readings(measure_id, read_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_company_cycles ON company_cycles(unit_id, no)");
  // At most one round runs per department, whatever happens to the process in between.
  db.run("CREATE UNIQUE INDEX IF NOT EXISTS idx_company_cycles_running ON company_cycles(unit_id) WHERE state = 'running'");
}

export function createCompanyModule(deps: CompanyDeps) {
  const { db } = deps;
  const all = <T = Row>(sql: string, ...args: any[]) => db.query(sql).all(...args) as T[];
  const one = <T = Row>(sql: string, ...args: any[]) => db.query(sql).get(...args) as T | null;
  const clip = (value: unknown, max: number): string => { const line = flat(deps.redact(String(value ?? ""))); return line.length <= max ? line : `${line.slice(0, max - 1)}…`; };
  const day = (value: string): string => Number.isFinite(Date.parse(value)) ? new Intl.DateTimeFormat("sv-SE", { timeZone: deps.timeZone() }).format(new Date(value)) : "";
  const who = (id: string): string => !id || id === deps.hubBotId ? "허브봇" : deps.peerLabel(id);
  let running = false;
  let timer: ReturnType<typeof setInterval> | null = null;
  /** Lost on restart, which only means one try sooner. */
  const rest = new Map<number, { until: number; failures: number }>();

  // -- Data ----------------------------------------------------------------

  const units = () => all<UnitRow>("SELECT * FROM company_units WHERE hub_id = ? AND status != 'closed' ORDER BY parent_id IS NOT NULL, id", HUB);
  const unitOf = (id: number) => one<UnitRow>("SELECT * FROM company_units WHERE id = ? AND hub_id = ?", id, HUB);
  const measureOf = (id: number) => one<MeasureRow>("SELECT * FROM company_measures WHERE id = ? AND hub_id = ?", id, HUB);
  const measuresOf = (unitId: number) => all<MeasureRow>("SELECT * FROM company_measures WHERE unit_id = ? AND active = 1 ORDER BY kind DESC, id", unitId);
  const cyclesOf = (unitId: number, limit: number) => all<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state != 'draft' ORDER BY no DESC LIMIT ?", unitId, limit);
  const running_ = (unitId: number) => one<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'running'", unitId);
  const betsOf = (cycle: CycleRow): Bet[] => parse<Bet[]>(cycle.bets_json, []);
  const saveBets = (cycle: CycleRow, bets: Bet[]) => { cycle.bets_json = JSON.stringify(bets); db.run("UPDATE company_cycles SET bets_json = ? WHERE id = ?", [cycle.bets_json, cycle.id]); };
  const cardOf = (cycle: CycleRow) => parse<Card | null>(cycle.card_json, null);
  const saveCard = (cycle: CycleRow, card: Card | null) => { cycle.card_json = card ? JSON.stringify(card) : ""; db.run("UPDATE company_cycles SET card_json = ? WHERE id = ?", [cycle.card_json, cycle.id]); };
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
  /** At the target the owner agreed to. It is still read, and work starts again when it slips. */
  function isReached(measure: MeasureRow): boolean {
    const { value } = standing(measure);
    // A number nobody can read any more says nothing about today.
    if (readings(measure.id).slice(-UNREAD_TO_ASK).every((row) => row.value === null)) return false;
    return measure.target !== null && measure.target_state === "confirmed" && value !== null && (measure.better === "up" ? value >= measure.target : value <= measure.target);
  }
  const unitLabel = (measure: MeasureRow): string => `${measure.unit}${measure.window === "total" ? "/주" : ""}`;
  const said = (measure: MeasureRow, value: number | null): string => value === null ? "못 잼" : `${value.toLocaleString("en-US")}${unitLabel(measure)}`;

  function record(measure: MeasureRow, reading: { value: number | null; note?: string; at?: string; ref?: string; by: string }): void {
    db.run("INSERT INTO company_readings (measure_id, value, note, read_at, source_ref, by_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
      [measure.id, reading.value, clip(reading.note, 200), reading.at ?? iso(Date.now()), reading.ref ?? "", reading.by, iso(Date.now())]);
  }

  /** Work moves its measure towards the goal. Only finding something out may leave it where it is. */
  const isTowards = (measure: MeasureRow, kind: BetKind, expect: number): boolean =>
    expect === 0 ? kind === "research" : expect > 0 === (measure.better === "up");
  /** What a piece of work is for, in the terms of its measure. */
  const aim = (bet: Bet, measure: MeasureRow): string => bet.expect !== 0 ? `"${measure.name}"을(를) ${bet.expect > 0 ? "+" : ""}${bet.expect}${unitLabel(measure)} 움직이기 위한 일`
    : bet.shows_by ? `"${measure.name}"을(를) 움직이기 위한 일. 결과는 ${bet.shows_by}에 보임` : `"${measure.name}"을(를) 움직일 길을 알아보는 일`;

  /** What a task is for, for whoever works on it or looks into it. "" when it belongs to no goal. */
  function goalOf(taskId: number): string {
    for (const cycle of all<CycleRow>("SELECT * FROM company_cycles WHERE state != 'draft' AND EXISTS (SELECT 1 FROM json_each(bets_json) WHERE json_extract(value, '$.task_id') = ?) ORDER BY id DESC LIMIT 1", taskId)) {
      const bet = betsOf(cycle).find((item) => item.task_id === taskId);
      const unit = bet && unitOf(cycle.unit_id);
      const measure = bet && measureOf(bet.measure_id);
      if (unit && measure) return `${unit.name}: ${unit.goal}. ${aim(bet, measure)}. 평가 ${day(cycle.review_at)}`;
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
      parent_id: parent, name: has("name") || !old ? text(body.name, 60, "name", true) : old.name,
      unit_kind: pick(body.unit_kind, UNIT_KINDS, (old?.unit_kind && UNIT_KINDS.includes(old.unit_kind as UnitKind) ? old.unit_kind : "unit") as UnitKind, "unit_kind"),
      goal: has("goal") ? text(body.goal, 300, "goal") : old?.goal ?? "",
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
      // A new number is asked about anew, also after a no to the old one.
      target_state: pick(body.target_state, ["proposed", "confirmed", "declined"] as const, old && (!has("target") || body.target === old.target) ? old.target_state : "proposed", "target_state"),
      read_days: number(body.read_days, old?.read_days ?? 7, 1, 90, "read_days"), active: body.active === false ? 0 : 1,
    };
    // Values of another kind are another measure. Mixing them would invent a change.
    if (old && (row.window !== old.window || row.source !== old.source || row.unit !== old.unit) && readings(old.id).length) throw refuse("a measure with readings keeps its unit, window and source; add a new one instead");
    const cycle = running_(unitId);
    if (old && (row.kind !== old.kind || row.better !== old.better || !row.active) && cycle && betsOf(cycle).some((bet) => bet.measure_id === old.id)) throw refuse("the running round is judged by this measure; change it after the review");
    const names = Object.keys(row) as Array<keyof typeof row>;
    if (old) db.run(`UPDATE company_measures SET ${names.map((name) => `${name} = ?`).join(", ")}, updated_at = ? WHERE id = ?`, [...names.map((name) => row[name]), now, old.id]);
    else db.run(`INSERT INTO company_measures (unit_id, ${names.join(", ")}, created_at, updated_at) VALUES (?, ${names.map(() => "?").join(", ")}, ?, ?)`, [unitId, ...names.map((name) => row[name]), now, now]);
  }

  /** A reading somebody brings in by hand, with where it stands. */
  function addReading(body: Record<string, unknown>, by: string): void {
    const measure = measureOf(Number(body.measure_id));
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
      const kind = pick(raw.kind, ["research", "poc", "execute"] as const, "execute", "kind"), expect = number(raw.expect, 0, -1e12, 1e12, "expect");
      if (!isTowards(measure, kind, expect)) throw refuse("expect must move the measure towards the goal; only research may leave it at 0");
      return { kind, title: clip(task.title, 120), bot_id: String(parse<string[]>(task.assignees_json, [])[0] ?? ""), message: "",
        measure_id: measure.id, expect, done_when: text(raw.done_when, 200, "done_when", true), days: 7, task_id: taskId };
    });
    if (!bets.length) throw refuse("a round needs at least one bet");
    // The work may have begun before anyone wrote the round down.
    const begun = body.started_at === undefined ? Date.now() : Date.parse(String(body.started_at));
    if (!Number.isFinite(begun) || begun > Date.now() + 5 * MINUTE_MS || begun < Date.now() - 90 * DAY_MS) throw refuse("started_at must be a time in the last 90 days");
    const review = Date.parse(String(body.review_at ?? ""));
    if (!Number.isFinite(review) || review <= Date.now()) throw refuse("review_at must be a coming time");
    open(unit, { situation: text(body.situation, 400, "situation"), because: text(body.because, 400, "because"), changed: text(body.changed, 400, "changed"), bets, startedAt: iso(begun), reviewAt: iso(review), state: "running", evidence: [] });
    deps.onChange();
  }

  function open(unit: UnitRow, plan: { situation: string; because: string; changed: string; bets: Bet[]; startedAt?: string; reviewAt: string; state: "draft" | "running"; evidence: Evidence[] }): CycleRow {
    const no = Number(one("SELECT COALESCE(MAX(no), 0) + 1 AS no FROM company_cycles WHERE unit_id = ? AND state != 'draft'", unit.id)!.no);
    const { lastInsertRowid } = db.run("INSERT INTO company_cycles (unit_id, no, state, started_at, review_at, situation, because, changed, bets_json, evidence_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
      [unit.id, no, plan.state, plan.startedAt ?? iso(Date.now()), plan.reviewAt, plan.situation, plan.because, plan.changed, JSON.stringify(plan.bets), JSON.stringify(plan.evidence)]);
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
    const paused = new Set(deps.listBots().filter((item) => item.muted).map((item) => item.id));
    for (const [botId, items] of byBot) {
      const id = paused.has(botId) ? null : deps.sendToBot(botId, question(unit, items));
      if (id === null) for (const item of items) record(item, { value: null, note: `${who(botId)}에게 물을 수 없음${paused.has(botId) ? " (멈춰 둔 봇)" : ""}`, ref: "", by: deps.hubBotId });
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
    for (const ask of all<AskRow>("SELECT * FROM company_asks WHERE hub_id = ? AND state = 'waiting' ORDER BY id", HUB)) {
      const unit = unitOf(ask.unit_id);
      if (!unit || unit.status === "closed") {
        db.run("UPDATE company_asks SET state = 'done' WHERE id = ?", [ask.id]);
        continue;
      }
      const wanted = parse<number[]>(ask.measure_ids_json, []).map(measureOf).filter((item): item is MeasureRow => item !== null);
      const { said_, found, settled, unclear } = await answersTo(ask, unit, wanted, nowMs);
      const quietFor = nowMs - Date.parse(ask.asked_at);
      const missing = wanted.filter((item) => !found.has(item.id));
      // A bot may still correct what it just wrote.
      if (quietFor <= GIVE_UP_MS && (missing.length || !settled || unclear)) {
        if (missing.length && ask.tries === 1 && quietFor > ASK_AGAIN_MS && (settled || !said_.length)) {
          if (!said_.length) deps.reconnect(ask.bot_id);
          const muted = deps.listBots().some((item) => item.id === ask.bot_id && item.muted);
          const again = muted ? null : deps.sendToBot(ask.bot_id, question(unit, missing));
          db.run("UPDATE company_asks SET tries = 2, message_ids_json = ? WHERE id = ?", [JSON.stringify([...parse<number[]>(ask.message_ids_json, []), ...(again ? [again] : [])]), ask.id]);
        }
        continue;
      }
      db.transaction(() => {
        for (const item of wanted) {
          const reading = found.get(item.id);
          if (reading) take(item, reading, ask);
          else record(item, { value: null, note: said_.length ? "답에 이 지표가 없음" : `${who(ask.bot_id)}이(가) 하루 동안 답하지 않음`, by: deps.hubBotId });
        }
        db.run("UPDATE company_asks SET state = 'done', seen_id = ? WHERE id = ?", [said_.at(-1)?.id ?? ask.seen_id, ask.id]);
      })();
      deps.onChange();
    }
    // What a reader corrects later on the same day still counts.
    for (const ask of all<AskRow>("SELECT * FROM company_asks WHERE hub_id = ? AND state = 'done' AND asked_at > ? ORDER BY id", HUB, iso(nowMs - GIVE_UP_MS))) {
      const unit = unitOf(ask.unit_id);
      if (!unit || unit.status === "closed") continue;
      const wanted = parse<number[]>(ask.measure_ids_json, []).map(measureOf).filter((item): item is MeasureRow => item !== null);
      const { said_, found, settled, unclear } = await answersTo(ask, unit, wanted, nowMs, true);
      if (!settled || unclear) continue;
      for (const item of wanted) {
        const reading = found.get(item.id);
        const newest = readings(item.id).at(-1);
        if (reading && reading.value !== null && reading.value !== newest?.value && (!newest || reading.at > newest.read_at)) take(item, reading, ask);
      }
      db.run("UPDATE company_asks SET seen_id = ? WHERE id = ?", [said_.at(-1)!.id, ask.id]);
      deps.onChange();
    }
  }

  type Heard = { value: number | null; note: string; ref: string; at: string };
  type Found = Map<number, Heard>;
  /** One message gives one reading of a measure, however often it is looked at. */
  const take = (item: MeasureRow, heard: Heard, ask: AskRow): void => {
    if (!one("SELECT 1 FROM company_readings WHERE measure_id = ? AND source_ref = ?", item.id, heard.ref)) record(item, { ...heard, by: ask.bot_id });
  };
  const refId = (ref: string): number => Number(ref.replace("message:", ""));

  /** What the reader wrote back, and the numbers in it. `later`: only what came after the question was closed. `unclear`: words that nobody could look at yet. */
  async function answersTo(ask: AskRow, unit: UnitRow, wanted: MeasureRow[], nowMs: number, later = false): Promise<{ said_: Row[]; found: Found; settled: boolean; unclear: boolean }> {
    const ids = parse<number[]>(ask.message_ids_json, []);
    const names = (row: Row, item: MeasureRow): boolean => new RegExp(`지표\\s*#?${item.id}(?!\\d)`, "u").test(String(row.text ?? ""));
    // Its own room with HubBot, or a reply to the question itself. What it tells others elsewhere is no answer.
    const said_ = all("SELECT id, text, sent_at FROM messages WHERE from_id = ? AND id > ? AND COALESCE(from_kind, '') != 'system' AND (room_id = ? OR reply_to_id IN (SELECT value FROM json_each(?))) ORDER BY id DESC LIMIT 20",
      ask.bot_id, later ? Math.max(ask.seen_id, ids[0] ?? 0) : ids[0] ?? 0, `direct:${ask.bot_id}`, JSON.stringify(ids)).reverse().filter((row) => !later || wanted.some((item) => names(row, item)));
    const found: Found = new Map();
    // Taken already, while another number of the same question was still missing.
    for (const item of wanted) for (const row of readings(item.id)) if (row.by_id === ask.bot_id && refId(row.source_ref) > (ids[0] ?? 0)) found.set(item.id, { value: row.value, note: row.note, ref: row.source_ref, at: row.read_at });
    for (const row of said_) for (const item of wanted) {
      const reading = readingIn(String(row.text ?? ""), item);
      if (reading && row.id > refId(found.get(item.id)?.ref ?? "0")) found.set(item.id, { ...reading, ref: `message:${row.id}`, at: row.sent_at });
    }
    const settled = said_.length > 0 && Date.parse(said_.at(-1)!.sent_at) < nowMs - SETTLE_MS;
    // Not said plainly yet, or spoken of again after it was.
    const open_ = wanted.filter((item) => { const got = found.get(item.id); return got ? said_.some((row) => row.id > refId(got.ref) && names(row, item)) : !later || said_.some((row) => names(row, item)); });
    // The same words are looked at once.
    let unclear = open_.length > 0 && settled && said_.at(-1)!.id > ask.seen_id;
    if (unclear && spent() < deps.settings.tokensPerWeek * REVIEW_SHARE) {
      const looked = await loosely(unit, open_, said_);
      unclear = !looked;
      for (const [id, reading] of looked ?? []) if (refId(reading.ref) > refId(found.get(id)?.ref ?? "0")) found.set(id, reading);
      // These words are not looked at again, so what was found in them is kept now.
      if (looked && !later) db.transaction(() => {
        for (const item of open_) { const heard = looked.get(item.id); if (heard && heard.value !== null && found.get(item.id) === heard) take(item, heard, ask); }
        db.run("UPDATE company_asks SET seen_id = ? WHERE id = ?", [said_.at(-1)!.id, ask.id]);
      })();
    }
    return { said_, found, settled, unclear };
  }

  /** An answer in the bot's own words: HubBot finds the numbers, and code checks that they stand there. Null when no answer came. */
  async function loosely(unit: UnitRow, items: MeasureRow[], said_: Row[]): Promise<Found | null> {
    const answer = await deps.ask("company_measure", JSON.stringify({ measures: items.map((item) => ({ id: item.id, name: item.name, unit: item.unit, window: item.window })), answers: said_.map((row) => ({ message: row.id, text: clip(row.text, 3000) })) })).catch(() => null);
    talked(unit, "measure", answer?.tokens ?? 0, answer ? "" : "no answer");
    if (!answer) return null;
    const out: Found = new Map();
    const rows = jsonIn(answer.text).readings;
    for (const row of Array.isArray(rows) ? rows as Row[] : []) {
      const from = said_.find((item) => item.id === row?.message);
      const item = items.find((one_) => one_.id === row?.id);
      const quote = flat(row?.quote), words = flat(from?.text);
      const at = quote.length < 2 ? -1 : words.indexOf(quote);
      if (from && item && at >= 0 && standsIn(quote, row.value, item.unit, words.slice(Math.max(0, at - 12), at))) out.set(item.id, { value: row.value, note: quote.slice(0, 200), ref: `message:${from.id}`, at: from.sent_at });
    }
    return out;
  }

  // -- Judge ---------------------------------------------------------------

  const isClosed = (bet: Bet): boolean => ["done", "review"].includes(String(one("SELECT status FROM tasks WHERE id = ?", bet.task_id ?? 0)?.status ?? ""));
  /** The end of a report often holds its result, so a long one keeps both ends. */
  const bothEnds = (raw: unknown): string => { const line = flat(deps.redact(String(raw ?? ""))); return line.length <= 1500 ? line : `${line.slice(0, 900)} … ${line.slice(-580)}`; };

  /**
   * What was written about this work in this round, oldest first. `own`: by a bot
   * that had the work when it wrote. The rest, like a handover or a person who
   * sends the work back, is there so that an old report is not read alone.
   */
  function wordsOn(bet: Bet, since: string): Array<{ ref: string; by: string; own: boolean; text: string }> {
    const task = one("SELECT assignees_json, updates_json FROM tasks WHERE id = ?", bet.task_id ?? 0);
    if (!task) return [];
    const log = parse<Row[]>(task.updates_json, []).filter((entry) => entry.at >= since);
    // The hub logs a reply only for a bot that had the task at that time.
    const bots = new Set([bet.bot_id, ...parse<string[]>(task.assignees_json, []), ...log.filter((entry) => entry.kind === "reply").map((entry) => String(entry.by))]);
    bots.delete(deps.hubBotId); bots.delete("");
    const sent = new Map<number, Row>();
    for (const row of all("SELECT id, from_id, text, sent_at FROM messages WHERE room_id = ? AND sent_at >= ? AND COALESCE(from_kind, '') != 'system' ORDER BY id DESC LIMIT 12", `task:${bet.task_id}`, since)) sent.set(row.id, row);
    const lines: Array<{ ref: string; by: string; own: boolean; text: string; at: string }> = [];
    for (const entry of log.slice(-12)) {
      // The log holds only the start of a reply. The message itself may stand in another room.
      const start = flat(entry.text).replace(/…$/, "").slice(0, 60), around = Date.parse(entry.at);
      const whole = entry.kind !== "reply" || !start || !Number.isFinite(around) ? undefined
        : all("SELECT id, from_id, text, sent_at FROM messages WHERE from_id = ? AND sent_at BETWEEN ? AND ? ORDER BY id DESC LIMIT 5", entry.by, iso(around - MINUTE_MS), iso(around + MINUTE_MS)).find((row) => flat(row.text).startsWith(start));
      if (whole) sent.set(whole.id, whole);
      else lines.push({ ref: `task:${bet.task_id}`, by: entry.by, own: entry.kind === "reply" && bots.has(entry.by), text: entry.text, at: entry.at });
    }
    for (const row of sent.values()) lines.push({ ref: `message:${row.id}`, by: row.from_id, own: bots.has(row.from_id), text: row.text, at: row.sent_at });
    for (const row of all("SELECT id, bot_id, status, summary, next_action, needs_ceo_decision, updated_at FROM shared_states WHERE task_id = ? AND updated_at >= ? AND superseded_by IS NULL AND poison_flagged = 0 ORDER BY updated_at DESC LIMIT 4", bet.task_id, since)) {
      lines.push({ ref: `state:${row.id}`, by: row.bot_id, own: bots.has(row.bot_id), at: row.updated_at, text: `[원장 ${row.status}${row.needs_ceo_decision ? ", 사람의 결정을 기다림" : ""}] ${bothEnds(row.summary)}${flat(row.next_action) ? ` / 다음: ${row.next_action}` : ""}` });
    }
    return lines.sort((a, b) => String(a.at).localeCompare(String(b.at))).map(({ ref, by, own, text }) => ({ ref, by, own, text: bothEnds(text) })).filter((row) => row.text).slice(-16);
  }

  /**
   * A check that is booked for later keeps a task open although its work is done.
   * HubBot finds the bot's words for it, and code checks that they stand there.
   * Without an answer the work counts as unfinished, as its task says. Nothing is
   * written here: when the judging fails, the next try reads anew.
   */
  async function hearFinished(unit: UnitRow, cycle: CycleRow): Promise<void> {
    const bets = betsOf(cycle);
    const open_ = bets.filter((bet) => bet.task_id !== undefined && !bet.held && bet.outcome !== "dropped" && !isClosed(bet)).map((bet) => ({ bet, words: wordsOn(bet, cycle.started_at) })).filter((item) => item.words.some((row) => row.own));
    if (!open_.length) return;
    const answer = await deps.ask("company_finished", JSON.stringify({ works: open_.map(({ bet, words }) => ({
      task: bet.task_id, title: bet.title, done_when: bet.done_when, words: words.map((row, index) => ({ n: index + 1, by: who(row.by), worker: row.own, text: row.text })) })) })).catch(() => null);
    talked(unit, "finished", answer?.tokens ?? 0, answer ? "" : "no answer");
    const rows = answer ? jsonIn(answer.text).finished : null;
    for (const row of Array.isArray(rows) ? rows as Row[] : []) {
      const item = open_.find((one_) => one_.bet.task_id === Number(row?.task));
      const from = item?.words[Number(row?.n) - 1];
      const quote = typeof row?.quote === "string" ? flat(row.quote) : "";
      if (item && from?.own && quote.length >= 4 && from.text.includes(quote)) item.bet.finished = { quote: clip(quote, 160), ref: from.ref, by: from.by };
    }
    cycle.bets_json = JSON.stringify(bets);
  }

  /** What each piece of work did to its measure. Plain arithmetic. */
  function weigh(cycle: CycleRow): Bet[] {
    return betsOf(cycle).map((bet) => {
      const measure = measureOf(bet.measure_id);
      if (!measure || bet.outcome === "dropped") return bet;
      const task = bet.task_id ? one("SELECT status FROM tasks WHERE id = ?", bet.task_id) : null;
      // Somebody took the task away: that says nothing about the way of working.
      if (bet.task_id && !task) return { ...bet, outcome: "dropped" as const };
      const start = standing(measure, cycle.started_at);
      const after = standing(measure, iso(Date.now()), cycle.started_at).value;
      // A value from long before the round shows what happened before it, not in it.
      const before = Date.parse(start.at) >= Date.parse(cycle.started_at) - Math.max(FRESH_MS, (measure.read_days + 1) * DAY_MS) ? start.value : null;
      const change = before === null || after === null ? null : (after - before) * (measure.better === "down" ? -1 : 1);
      const enough = Math.abs(bet.expect) * MOVED_SHARE;
      const outcome: Outcome = bet.held || !(bet.finished || ["done", "review"].includes(String(task?.status ?? ""))) ? "not_done" : bet.expect === 0 ? "answered" : change === null ? "unread" : change >= enough ? "moved" : change <= -enough ? "worse" : "flat";
      return { ...bet, before, after, outcome };
    });
  }
  const failed = (bet: Bet): boolean => bet.outcome === "flat" || bet.outcome === "worse";
  const helped = (bet: Bet): boolean => bet.outcome === "moved";

  /** That a bot says it is finished is its report, not something the hub has checked, and it reads that way. */
  const outcomeLabel = (bet: Bet): string => {
    if (!bet.outcome) return "";
    const label = bet.outcome !== "answered" || (!bet.shows_by && !bet.finished) ? OUTCOME_LABEL[bet.outcome] : bet.finished ? "끝났다고 보고받음" : "끝냄";
    return `${label}${bet.finished && bet.outcome !== "answered" ? " (일이 끝났다는 것은 봇의 보고)" : ""}${bet.outcome === "answered" && bet.shows_by ? `, 결과는 ${bet.shows_by}에 보임` : ""}`;
  };
  const betLine = (bet: Bet): string => {
    const measure = measureOf(bet.measure_id);
    return `${bet.task_id ? `task:${bet.task_id} ` : ""}[${BET_LABEL[bet.kind]}] ${bet.title} (${who(bet.bot_id)}): "${measure?.name ?? ""}" ${bet.expect > 0 ? "+" : ""}${bet.expect} 기대${bet.shows_by && !bet.outcome ? ` (결과는 ${bet.shows_by}에 보임)` : ""}${bet.outcome ? `, 결과 ${outcomeLabel(bet)}${measure && bet.before !== undefined ? ` (${said(measure, bet.before ?? null)} → ${said(measure, bet.after ?? null)})` : ""}` : ""}${bet.finished ? `, 업무는 열려 있지만 ${who(bet.finished.by)}이(가) 끝냈다고 함: "${bet.finished.quote}"` : ""}`;
  };
  /** A window longer than the round still holds days from before it, so a change shows late. */
  const windowLine = (measure: MeasureRow): string => measure.window === "28d" ? ", 최근 28일 합계라 회차보다 앞선 날도 섞여 있음" : measure.window === "7d" ? ", 최근 7일" : measure.window === "day" ? ", 하루" : "";
  const measureLine = (measure: MeasureRow): string => {
    const known = readings(measure.id).slice(-8);
    const stand = standing(measure);
    return `지표 ${measure.id} "${measure.name}" (${measure.kind === "result" ? "결과" : "활동"}, ${measure.better === "up" ? "높을수록" : "낮을수록"} 좋음${windowLine(measure)}${measure.source === "hub" ? ", 허브가 셈" : `, 재는 봇 ${who(measure.reader_bot_id)}`}): 지금 ${said(measure, stand.value)}`
      + `${measure.target !== null ? `, 목표 ${measure.target.toLocaleString("en-US")}${unitLabel(measure)}${measure.target_by ? ` (${measure.target_by}까지)` : ""}${measure.target_state === "confirmed" ? "" : " 아직 정해지지 않음"}` : ", 목표값 없음"}`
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
  /** Finished work whose result shows after its round. It stays in view until that day has passed for a while. */
  const awaited = (unit: UnitRow): string => {
    const since = day(iso(Date.now() - AWAITED_MS)), today = day(iso(Date.now()));
    const lines = cyclesOf(unit.id, 30).filter((cycle) => cycle.state === "done").reverse().flatMap((cycle) => betsOf(cycle).filter((bet) => bet.outcome === "answered" && bet.shows_by && bet.shows_by >= since).map((bet) => {
      const measure = measureOf(bet.measure_id);
      return `${cycle.no}회차 ${bet.title}: 결과가 보일 날 ${bet.shows_by}${bet.shows_by! <= today ? " (지남)" : ""}${measure ? `, 그때 ${said(measure, bet.after ?? null)}, 지금 ${said(measure, standing(measure).value)}` : ""}`;
    }));
    return lines.length ? `[결과를 기다리는 일]\n${lines.join("\n")}` : "";
  };
  /** Lines the code itself wrote are grounds too: they hold the numbers. */
  const grounds = (lines: string[]): ReadLine[] => lines.flatMap((block) => block.split("\n")).map((line) => ({ text: flat(line), at: "" })).filter((line) => line.text);

  const talked = (unit: UnitRow, step: string, tokens: number, error = ""): void => { db.run("INSERT INTO company_talks (unit_id, step, at, tokens, error) VALUES (?, ?, ?, ?, ?)", [unit.id, step, iso(Date.now()), tokens, error]); };

  async function talkAbout(unit: UnitRow, step: "judge" | "plan", parts: string[], read: ReadLine[], check: (args: Record<string, unknown>, botsRead: Set<string>) => string) {
    const talk = await deps.talk({ read: `company_${step}_read`, last: `company_${step}`, finish: step, tokensLeft: TALK_TOKENS, maxMs: TALK_MS, callMs: CALL_MS, check }, () => parts.join("\n\n"), read);
    talked(unit, step, talk.input + talk.output, talk.error);
    return talk;
  }

  async function judge(unit: UnitRow, cycle: CycleRow): Promise<boolean> {
    await hearFinished(unit, cycle);
    const bets = weigh(cycle);
    const parts = [...setting(unit), `[이번 회차] ${cycle.no}회차, ${day(cycle.started_at)} 시작\n상황: ${cycle.situation}\n왜 이렇게 했나: ${cycle.because}`, `[코드가 센 결과]\n${bets.map(betLine).join("\n") || "한 일이 없음"}`, past(unit, 4) ? `[지난 회차]\n${past(unit, 4)}` : "", awaited(unit)].filter(Boolean);
    const read = grounds(parts);
    const talk = await talkAbout(unit, "judge", parts, read, (args) => !["keep", "change", "stop"].includes(String(args.verdict)) ? "verdict는 keep, change, stop 가운데 하나입니다." : flat(args.learned) ? "" : "learned가 비어 있습니다.");
    if (!talk.args) return false;
    const verdict = talk.args.verdict as "keep" | "change" | "stop";
    const learned = clip(talk.args.learned, 400);
    const evidence = groundedEvidence(talk.args.evidence, read);
    // What was tried did not move, and nothing else did: then there is nothing to keep.
    const kept = verdict === "keep" && bets.some(failed) && !bets.some(helped) ? "change" : verdict;
    const card = cardOf(cycle);
    if (card && card.id !== null && !card.answered) deps.withdraw(card.id);
    db.run("UPDATE company_cycles SET state = 'done', done_at = ?, verdict = ?, learned = ?, bets_json = ?, evidence_json = ? WHERE id = ? AND state = 'running'",
      [iso(Date.now()), kept, evidence.length ? learned : `${learned} (짐작: 기록에서 확인하지 못함)`, JSON.stringify(bets), JSON.stringify(evidence), cycle.id]);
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
    const done = all<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'done' ORDER BY no DESC LIMIT ?", unit.id, STUCK_ROUNDS);
    if (done.length === STUCK_ROUNDS && done.every((cycle) => betsOf(cycle).some(failed) && !betsOf(cycle).some(helped))) {
      deps.queueBriefing({ key: `stuck:${unit.id}:${done[0]!.no}`, decision: true, title: `${unit.name}: ${STUCK_ROUNDS}회차 동안 결과가 움직이지 않음`, summary: `배운 것: ${clip(done[0]!.learned, 200)} 방향이나 목표를 바꿀까요?` });
    }
  }

  // -- Plan ----------------------------------------------------------------

  /** Keeps only work that names a result it should move, by how much, and a bot that HubBot looked at. `wrong` says why the rest cannot be used. */
  function betsIn(unit: UnitRow, raw: unknown, botsRead: Set<string>, evidence: Evidence[]): { bets: Bet[]; wrong: string[] } {
    const bots = new Map(deps.listBots().filter((item) => !item.outside && !item.muted).map((item) => [item.id, item]));
    const titles = new Set<string>();
    const results = new Map(measuresOf(unit.id).filter((item) => item.kind === "result").map((item) => [item.id, item]));
    const wrong: string[] = [];
    const review = day(iso(Date.now() + unit.review_days * DAY_MS)), far = day(iso(Date.now() + LATE_MS));
    const bets = (Array.isArray(raw) ? raw as Row[] : []).flatMap((item): Bet[] => {
      const measure = results.get(Number(item?.measure_id));
      const expect = Number(item?.expect);
      const title = clip(item?.title, 100), message = clip(item?.message, 900), doneWhen = clip(item?.done_when, 200);
      const refuse_ = (why: string): Bet[] => { wrong.push(`"${title || "제목 없음"}": ${why}`); return []; };
      if (!title || message.length < 10 || !doneWhen) return refuse_("title, message, done_when을 모두 적어야 합니다.");
      if (titles.has(title)) return refuse_("같은 제목이 두 번 있습니다.");
      if (!measure) return refuse_(`measure_id는 결과 지표 ${[...results.keys()].join(", ")} 가운데 하나여야 합니다.`);
      if (!bots.has(item.bot_id)) return refuse_(`${clip(item.bot_id, 40)}은(는) 일을 맡길 수 있는 봇이 아닙니다(없거나, 밖의 봇이거나, 멈춰 둔 봇). [봇]에서 다시 고릅니다.`);
      if (!botsRead.has(item.bot_id)) return refuse_(`${who(item.bot_id)}을(를) 아직 읽지 않았습니다. read_bot으로 먼저 읽습니다.`);
      if (!Number.isFinite(expect)) return refuse_("expect는 숫자입니다.");
      const asked = item.kind === "research" || item.kind === "poc" ? item.kind as BetKind : "execute";
      // Without a record behind the plan it is a guess, and a guess is tried small.
      const kind: BetKind = asked === "execute" && !evidence.length ? "poc" : asked;
      const shows = flat(item.shows_by);
      const latest = measure.target_by && measure.target_by < far ? measure.target_by : far;
      const later = expect === 0 && kind !== "research";
      if (later && (!/^\d{4}-\d{2}-\d{2}$/.test(shows) || shows <= review || shows > latest)) return refuse_(`expect가 0이면 이번 회차에 결과가 보이지 않는 일입니다. 결과가 언제 보이는지 shows_by에 날짜로 적습니다(${review} 뒤, ${latest}까지). 이번 회차에 움직일 수 있으면 expect에 그 양을 적습니다.`);
      if (!later && !isTowards(measure, kind, expect)) return refuse_(`expect는 목표 쪽으로 움직이는 양입니다. "${measure.name}"은(는) ${measure.better === "up" ? "늘어야 하니 양수" : "줄어야 하니 음수"}로 적습니다.`);
      titles.add(title);
      return [{ kind, title, bot_id: item.bot_id, message, measure_id: measure.id, expect: round(expect), done_when: doneWhen, days: Math.min(unit.review_days, Math.max(1, Math.round(Number(item.days)) || 3)), ...(later ? { shows_by: shows } : {}) }];
    }).slice(0, MAX_BETS);
    return { bets, wrong: bets.length || wrong.length ? wrong : ["bets가 비어 있습니다. 목표에 가까워지게 하는 일을 하나 이상 적습니다."] };
  }

  /** Asks HubBot for work. Null when nothing usable came. */
  async function propose(unit: UnitRow, extra: string[] = []) {
    const last = cyclesOf(unit.id, 1).find((cycle) => cycle.state === "done") ?? null;
    const open_ = all("SELECT id, title, assignees_json FROM tasks WHERE status IN ('queued', 'in_progress') ORDER BY id DESC LIMIT 60").map((task) => `task:${task.id} ${clip(task.title, 70)} (${parse<string[]>(task.assignees_json, []).map(who).join(", ")})`);
    const parts = [...setting(unit), past(unit, 4) ? `[지난 회차]\n${past(unit, 4)}` : "[지난 회차]\n없음. 이번이 첫 회차임", awaited(unit), `[지금 열린 업무]\n${open_.join("\n") || "없음"}`, `[봇]\n${deps.botLines().join("\n")}`,
      `[이번 회차] 평가까지 ${unit.review_days}일. 일은 많아야 ${MAX_BETS}개.${last?.verdict === "change" ? " 지난 판단이 change이므로 방법이 달라져야 함" : last?.verdict === "stop" ? " 지난 판단이 stop이므로 하던 방법은 그만두고 다른 길을 찾아야 함" : ""}`, ...extra].filter(Boolean);
    const read = grounds(parts);
    const talk = await talkAbout(unit, "plan", parts, read, (args, botsRead) => {
      const { bets, wrong } = betsIn(unit, args.bets, botsRead, groundedEvidence(args.evidence, read));
      if (!bets.length) return wrong.join("\n");
      return last && last.verdict !== "keep" && !flat(args.changed) ? "changed에 지난 회차와 무엇이 달라졌는지 적습니다." : "";
    });
    if (!talk.args) return null;
    const evidence = groundedEvidence(talk.args.evidence, read);
    const { bets } = betsIn(unit, talk.args.bets, talk.botsRead, evidence);
    return bets.length ? { bets, evidence, changed: clip(talk.args.changed, 400), situation: clip(talk.args.situation, 400), because: clip(talk.args.because, 400) } : null;
  }

  /** What of this work the owner has to decide first. Null while a judgement is missing. */
  async function withHeld(unit: UnitRow, bets: Bet[]): Promise<Bet[] | null> {
    const out: Bet[] = [];
    for (const bet of bets) {
      const clear = await deps.mayGoAhead(`${unit.name} 목표를 위한 일: ${bet.title}`, `${bet.message}\n끝난 기준: ${bet.done_when}`);
      if (clear === null) return null;
      out.push(clear ? bet : { ...bet, held: true });
    }
    return out;
  }

  const carriesOut = (): boolean => deps.mode === "act" && deps.mayAct();

  /** The plan is written down first. What comes after it can then be tried again without thinking it all through once more. */
  async function plan(unit: UnitRow): Promise<boolean> {
    const found = await propose(unit);
    if (!found) return false;
    const draft = open(unit, { ...found, state: "draft", reviewAt: iso(Date.now() + unit.review_days * DAY_MS) });
    deps.onChange();
    return carriesOut() ? await begin(unit, draft, draft.bets_json) : true;
  }

  /** The newest plan that was written for the coming round and not begun. */
  function draftOf(unit: UnitRow): CycleRow | null {
    const draft = one<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'draft' ORDER BY id DESC LIMIT 1", unit.id);
    return draft && !cyclesOf(unit.id, 1).some((cycle) => cycle.no >= draft.no) ? draft : null;
  }
  /** What of a written plan can still be done: its bots are there, and nobody closed its measure. */
  function stillGood(unit: UnitRow, draft: CycleRow): Bet[] {
    const bots = new Set(deps.listBots().filter((item) => !item.outside && !item.muted).map((item) => item.id));
    const known = new Set(measuresOf(unit.id).filter((item) => item.kind === "result").map((item) => item.id));
    return betsOf(draft).filter((bet) => bots.has(bet.bot_id) && known.has(bet.measure_id));
  }

  /** Turns a written plan into the running round. */
  async function begin(unit: UnitRow, draft: CycleRow, betsJson: string): Promise<boolean> {
    const bets = await withHeld(unit, parse<Bet[]>(betsJson, []));
    if (!bets) return false;
    db.run("UPDATE company_cycles SET state = 'running', started_at = ?, review_at = ?, bets_json = ? WHERE id = ? AND state = 'draft'", [iso(Date.now()), iso(Date.now() + unit.review_days * DAY_MS), JSON.stringify(bets), draft.id]);
    const cycle = running_(unit.id);
    if (cycle?.id !== draft.id) return false;
    carryOut(unit, cycle);
    deps.queueBriefing({ key: `round:${unit.id}`, decision: false, title: `${unit.name} ${cycle.no}회차`, summary: roundLine(unit, cycle) });
    deps.onChange();
    return true;
  }

  // A step that reaches others is written down before it is taken. After a crash in
  // between, what it made is found again by its title instead of being made twice.
  const taskMade = (cycle: CycleRow, bet: Bet, bets: Bet[]): number | null => one(
    "SELECT id FROM tasks WHERE created_by = ? AND title = ? AND created_at >= ? AND EXISTS (SELECT 1 FROM json_each(assignees_json) WHERE value = ?) AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY id LIMIT 1",
    deps.hubBotId, bet.title, cycle.started_at, bet.bot_id, JSON.stringify(bets.map((item) => item.task_id ?? 0)))?.id ?? null;
  const cardMade = (cycle: CycleRow, title: string): number | null =>
    one("SELECT id FROM human_approvals WHERE requester_id = ? AND title = ? AND created_at >= ? AND status = 'pending' ORDER BY id DESC LIMIT 1", deps.hubBotId, title, cycle.started_at)?.id ?? null;
  /** Free to begin now: nobody has to be asked, or the owner agreed to this very work. */
  const startable = (bet: Bet): boolean => !bet.task_id && !bet.held && bet.outcome !== "dropped" && (bet.tries ?? 0) < MAX_TRIES && (Boolean(bet.approved) || deps.mayAct());

  /** Turns what is free to go into tasks, and puts the rest on the round's card. */
  function carryOut(unit: UnitRow, cycle: CycleRow): void {
    const bets = betsOf(cycle);
    for (const bet of bets.filter(startable)) {
      const measure = measureOf(bet.measure_id)!;
      const why = `${unit.name} 목표: ${unit.goal}. ${aim(bet, measure)}`;
      const id = (bet.tries ? taskMade(cycle, bet, bets) : null) ?? (() => {
        bet.tries = (bet.tries ?? 0) + 1;
        saveBets(cycle, bets);
        return deps.createTask({
          title: bet.title, botId: bet.bot_id, theme: unit.name, why, roomId: unit.room_id, startAt: iso(Date.now() + 5 * MINUTE_MS), dueAt: iso(Date.now() + bet.days * DAY_MS),
          description: `${bet.message}\n\n[왜] ${why}\n[끝난 기준] ${bet.done_when}\n[지킬 것] 돈, 삭제, 외부 발송·발행, 배포, 비밀값이 필요하면 지금까지처럼 대표님 승인을 먼저 받아 주세요. 끝나면 한 일이 아니라 결과를 숫자로 적어 주세요.`,
        });
      })();
      if (id !== null) bet.task_id = id;
      else if (bet.tries === MAX_TRIES) deps.queueBriefing({ key: `handout:${cycle.id}:${bet.title}`, decision: false, title: `${unit.name}: 일을 맡기지 못함`, summary: `"${bet.title}"을(를) ${who(bet.bot_id)}에게 맡기려 했지만 ${MAX_TRIES}번 다 업무를 만들지 못했습니다. 이번 회차에서는 하지 않은 일로 봅니다.` });
      saveBets(cycle, bets);
    }
    askOwner(unit, cycle);
  }

  /** Everything the owner has to settle in this round, on one card: held work and targets that are only proposed. */
  function askOwner(unit: UnitRow, cycle: CycleRow): void {
    let card = cardOf(cycle);
    if (!card) {
      const held = betsOf(cycle).filter((bet) => bet.held && bet.outcome !== "dropped");
      const targets = measuresOf(unit.id).filter((measure) => measure.kind === "result" && measure.target !== null && measure.target_state === "proposed");
      if (!held.length && !targets.length) return;
      card = { id: null, title: `${unit.name} ${cycle.no}회차: ${held.length ? "이대로 시작할까요?" : "목표값을 이렇게 정할까요?"}`, bets: held.map((bet) => bet.title), targets: targets.map((measure) => ({ id: measure.id, target: measure.target!, by: measure.target_by })), tries: 0, answered: false };
    }
    if (card.id !== null || card.tries >= MAX_TRIES) return;
    const shown = card;
    const held = betsOf(cycle).filter((bet) => shown.bets.includes(bet.title));
    const targets = shown.targets.flatMap((item) => { const measure = measureOf(item.id); return measure ? [{ ...item, measure }] : []; });
    card.id = card.tries ? cardMade(cycle, card.title) : null;
    if (card.id === null) {
      card.tries += 1;
      saveCard(cycle, card);
      card.id = deps.askPerson({ title: card.title, summary: [
        ...(held.length ? [`상황: ${clip(cycle.situation, 300)}`, ...held.map((bet, index) => `${index + 1}. ${clip(betLine(bet), 220)}\n   ${clip(bet.message, 200)}`)] : []),
        ...(targets.length ? [`${held.length ? "\n함께 정할 " : ""}목표값 (${clip(unit.goal, 160)})`, ...targets.map(({ measure, target, by }) => `- ${measure.name}: 지금 ${said(measure, standing(measure).value)} → ${said(measure, target)}${by ? ` (${by}까지)` : ""}`)] : []),
      ].join("\n").slice(0, 1900) });
    }
    saveCard(cycle, card);
  }

  /** Only the numbers that stood on the card. One that was changed since is a new proposal. */
  function settleTargets(card: Card, state: "confirmed" | "declined"): void {
    for (const item of card.targets) db.run("UPDATE company_measures SET target_state = ?, updated_at = ? WHERE id = ? AND target = ? AND target_by = ? AND target_state = 'proposed'", [state, iso(Date.now()), item.id, item.target, item.by]);
  }

  /** What the owner said on the card, for exactly what stood on it. False when HubBot could not act on it yet. */
  async function takeDecision(unit: UnitRow, cycle: CycleRow): Promise<boolean> {
    const card = cardOf(cycle);
    const answer = card && card.id !== null && !card.answered ? deps.approval(card.id) : null;
    // A card that was withdrawn is no answer, neither a yes nor a no.
    if (!card || !answer || !["approved", "rejected", "revised"].includes(answer.status)) return true;
    const isHeld = (bet: Bet) => Boolean(bet.held) && card.bets.includes(bet.title);
    // Work begins only while rounds are carried out. Until then the answer stays on the card.
    if (betsOf(cycle).some(isHeld) && deps.mode !== "act") return true;
    if (answer.status === "revised" && betsOf(cycle).some(isHeld)) {
      if (spent() >= deps.settings.tokensPerWeek * REVIEW_SHARE) return true;
      const left = betsOf(cycle).filter((bet) => !isHeld(bet));
      const redone = await propose(unit, [`[대표님이 고치라고 하신 것]\n${clip(answer.note, 600)}\n고칠 일:\n${betsOf(cycle).filter(isHeld).map(betLine).join("\n")}\n이 말씀대로 고친 일만 ${Math.max(1, MAX_BETS - left.length)}개까지 plan에 적습니다. 이번 회차의 다른 일은 그대로 두니 다시 적지 않습니다.`]);
      if (!redone) return false;
      // The owner is already looking at this one. Without a judgement it goes back to them.
      const redoneBets = (await withHeld(unit, redone.bets)) ?? redone.bets.map((bet) => ({ ...bet, held: true }));
      const names = new Set(left.map((bet) => bet.title));
      db.transaction(() => {
        saveBets(cycle, [...left, ...redoneBets.slice(0, Math.max(1, MAX_BETS - left.length)).map((bet) => names.has(bet.title) ? { ...bet, title: `${bet.title} (고친 일)` } : bet)]);
        settleTargets(card, "declined");
        saveCard(cycle, null);
      })();
    } else {
      const yes = answer.status === "approved";
      db.transaction(() => {
        saveBets(cycle, betsOf(cycle).map((bet) => !isHeld(bet) ? bet : yes ? { ...bet, held: false, approved: true, message: answer.note ? `${bet.message}\n대표님 말씀: ${clip(answer.note, 300)}` : bet.message } : { ...bet, held: false, outcome: "dropped" }));
        settleTargets(card, yes ? "confirmed" : "declined");
        saveCard(cycle, { ...card, answered: true });
      })();
    }
    if (answer.status === "revised" && card.targets.length) {
      deps.queueBriefing({ key: `targets:${cycle.id}`, decision: false, title: `${unit.name} 목표값은 아직 정하지 않음`, summary: `고치라고 하신 말씀: ${clip(answer.note, 300)} 숫자는 웹 허브봇 방의 회사 버튼에서 바꾸시면 그대로 씁니다.` });
    }
    carryOut(unit, cycle);
    deps.onChange();
    return true;
  }

  function roundLine(unit: UnitRow, cycle: CycleRow): string {
    const before = all<CycleRow>("SELECT * FROM company_cycles WHERE unit_id = ? AND state = 'done' AND no < ? ORDER BY no DESC LIMIT 1", unit.id, cycle.no)[0];
    return clip([before ? `지난 회차에서 배운 것: ${before.learned}` : "", cycle.changed ? `바꾼 것: ${cycle.changed}` : `상황: ${cycle.situation}`, `이번에 할 일: ${betsOf(cycle).map((bet) => bet.title).join(", ")}`, `평가 ${day(cycle.review_at)}`].filter(Boolean).join(" / "), 580);
  }

  // -- The round -----------------------------------------------------------

  const spent = (): number => Number(one("SELECT COALESCE(SUM(tokens), 0) AS n FROM company_talks WHERE hub_id = ? AND at > ?", HUB, iso(Date.now() - 7 * DAY_MS))!.n);

  function due(cycle: CycleRow, nowMs: number): boolean {
    if (cycle.review_at <= iso(nowMs)) return true;
    if (Date.parse(cycle.started_at) > nowMs - EARLY_MS) return false;
    // A task that is gone counts as finished here and as dropped in `weigh`.
    return betsOf(cycle).every((bet) => bet.outcome === "dropped" || (bet.task_id !== undefined && String(one("SELECT status FROM tasks WHERE id = ?", bet.task_id)?.status ?? "done") === "done"));
  }

  /** The next step of one department. Returns false when an answer of HubBot's was no use. */
  async function step(unit: UnitRow, nowMs: number): Promise<boolean> {
    let cycle = running_(unit.id);
    if (cycle && !(await takeDecision(unit, cycle))) return false;
    if (!measuresOf(unit.id).some((measure) => measure.kind === "result")) return true;
    if (cycle) {
      // Work that could not be handed out the first time.
      if (deps.mode === "act" && (betsOf(cycle).some(startable) || cardOf(cycle)?.id === null)) carryOut(unit, cycle);
      const close = due(cycle, nowMs);
      const ready = measure(unit, close ? iso(Math.max(Date.parse(cycle.started_at), Math.min(Date.parse(cycle.review_at), nowMs) - 12 * HOUR_MS)) : iso(nowMs - Math.min(...measuresOf(unit.id).map((item) => item.read_days)) * DAY_MS));
      if (!close || !ready) return true;
      if (spent() >= deps.settings.tokensPerWeek * REVIEW_SHARE) return true;
      if (!(await judge(unit, cycle))) return false;
      cycle = null;
    }
    const draft = draftOf(unit);
    if (draft && !carriesOut() && draft.started_at > iso(nowMs - unit.review_days * DAY_MS)) return true;
    const results = measuresOf(unit.id).filter((item) => item.kind === "result");
    // Nothing left to move: only read on, as often as each measure wants it.
    if (results.every(isReached)) {
      measure(unit, iso(nowMs - Math.min(...results.map((item) => item.read_days)) * DAY_MS));
      return true;
    }
    if (!measure(unit, iso(nowMs - FRESH_MS))) return true;
    const ready = draft && carriesOut() && draft.started_at > iso(nowMs - DRAFT_MS) ? stillGood(unit, draft) : [];
    if (draft && ready.length) return await begin(unit, draft, JSON.stringify(ready));
    if (spent() >= deps.settings.tokensPerWeek) return true;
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
    const { bets_json: _bets, evidence_json, card_json: _card, ...plain } = cycle;
    const bets = cycle.state === "running" ? weigh(cycle).map((bet) => ({ ...bet, outcome: bet.outcome === "dropped" ? bet.outcome : undefined })) : betsOf(cycle);
    return { ...plain, evidence: parse(evidence_json, []), bets: bets.map((bet) => ({ ...bet, bot: who(bet.bot_id), kind_label: BET_LABEL[bet.kind], outcome_label: outcomeLabel(bet),
      task_status: bet.task_id ? one("SELECT status FROM tasks WHERE id = ?", bet.task_id)?.status ?? null : null })) };
  }

  /** The whole company as data: what the page, the report and HubBot all read. */
  function view() {
    return {
      mode: deps.mode, tokens_7d: spent(), bots: deps.listBots().map(({ id, name }) => ({ id, name })), hub_counts: Object.entries(deps.hubCounts).map(([name, item]) => ({ name, label: item.label })),
      units: units().map((unit) => {
        const { roles_json, ...plain } = unit;
        const roles = parse<Record<string, string>>(roles_json, {});
        const cycles = cyclesOf(unit.id, 13);
        return {
          ...plain, roles: Object.entries(roles).map(([role, id]) => ({ role, bot_id: id || deps.hubBotId, bot: who(id) })),
          measures: measuresOf(unit.id).map((measure) => {
            const known = readings(measure.id);
            const cycle = cycles.find((item) => item.state === "running");
            const { active: _active, ...rest_ } = measure;
            return {
              ...rest_, unit_label: unitLabel(measure), reached: isReached(measure), reader: measure.source === "hub" ? "허브" : who(measure.reader_bot_id), now: standing(measure), before: cycle ? standing(measure, cycle.started_at) : null,
              // Whoever does the work also reads its result. Worth knowing when the number is judged.
              self_read: Boolean(measure.reader_bot_id) && cycles.slice(0, 1).some((item) => betsOf(item).some((bet) => bet.bot_id === measure.reader_bot_id)),
              readings: known.slice(-30).map(({ value, note, read_at, source_ref }) => ({ value, note, read_at, source_ref })),
            };
          }),
          cycle: cycleView(cycles.find((item) => item.state === "running")), draft: cycleView(draftOf(unit)),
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
