/**
 * HubBot scheduled autonomous routines: store + IANA timezone scheduler.
 *
 * A routine is a recurring, pre-approved operating instruction ("매일 09:00에
 * 해커톤 진행 상황 점검"). This module owns ONLY persistence, validation and the
 * deterministic schedule math — the LLM turn itself lives in the Rust
 * `peers-hubbot` sidecar (the legacy `hubbot_engine.ts` was removed in the
 * 3A-2b final cutover) and the REST surface lives in `broker.remote-hub.ts`.
 *
 * Zero external dependencies: Bun's built-in `bun:sqlite` plus
 * `Intl.DateTimeFormat` (no date library, so DST/timezone math stays
 * deterministic and deploy-safe).
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";

// ---------------------------------------------------------------------------
// Shared shapes (public JSON contract — Web & Mobile read this verbatim)
// ---------------------------------------------------------------------------

export type HubBotRoutineScheduleKind = "interval" | "daily" | "weekly";
export type HubBotRoutineNotifyPolicy = "changes_only" | "always" | "on_blocker" | "briefing";
export type HubBotRoutineLastStatus = "idle" | "running" | "ok" | "silent" | "error";
export type HubBotRoutineRunStatus = "ok" | "silent" | "error";
export type HubBotRoutineTrigger = "schedule" | "manual";
export type HubBotRoutineSideEffectState = "unknown" | "none" | "present";

export interface PersistentRoutineFailureAlert {
  routine_id: number;
  routine_title: string;
  report_room_id: string;
  timezone: string;
  run_id: number;
  finished_at: number;
  consecutive_failures: number;
  retry_skipped_reason: string;
  dedup_key: string;
  timed_out: boolean;
  partial_result: boolean;
  side_effect_state: HubBotRoutineSideEffectState;
  has_side_effects: boolean | null;
  side_effect_actions: string[];
  summary: string;
}

export interface PersistentRoutineFailureAlertResult {
  id: number;
  dedup_key: string;
}

export type EnqueuePersistentRoutineFailureAlertInTx = (
  db: Database,
  alert: PersistentRoutineFailureAlert,
) => PersistentRoutineFailureAlertResult | null | undefined;

export interface HubBotRoutinesStoreOptions {
  enqueuePersistentFailureAlertInTx?: EnqueuePersistentRoutineFailureAlertInTx;
}

export interface ReconcilePendingPersistentAlertsResult {
  drained: number;
  remaining: number;
  items: Array<{ run_id: number; routine_id: number; id: number; dedup_key: string }>;
}

export const HUBBOT_ROUTINE_SCHEDULE_KINDS: readonly HubBotRoutineScheduleKind[] = Object.freeze([
  "interval",
  "daily",
  "weekly",
]);
export const HUBBOT_ROUTINE_NOTIFY_POLICIES: readonly HubBotRoutineNotifyPolicy[] = Object.freeze([
  "changes_only",
  "always",
  "on_blocker",
  "briefing",
]);
export const HUBBOT_BRIEFING_RETRY_DELAY_MS = 15 * 60_000;
export const HUBBOT_BRIEFING_MAX_RETRIES = 3;
export const HUBBOT_ROUTINE_MAX_RETRIES_DEFAULT = 2;
export const HUBBOT_ROUTINE_RETRY_BASE_MS_DEFAULT = 10 * 60_000;
export const HUBBOT_ROUTINE_TITLE_MAX = 120;
export const HUBBOT_ROUTINE_PROMPT_MAX = 4000;
export const HUBBOT_ROUTINE_SUMMARY_MAX = 500;
export const HUBBOT_ROUTINE_REPORT_ROOM_ID_MAX = 120;
export const HUBBOT_ROUTINE_INTERVAL_MIN_MINUTES = 5;
export const HUBBOT_ROUTINE_INTERVAL_MAX_MINUTES = 10_080;
export const HUBBOT_ROUTINE_INTERVAL_DEFAULT_MINUTES = 120;
export const HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY = "09:00";
export const HUBBOT_ROUTINE_DEFAULT_TIMEZONE = "Asia/Seoul";
export const HUBBOT_ROUTINE_DEFAULT_WEEKDAYS: readonly number[] = Object.freeze([1, 2, 3, 4, 5]);
export const HUBBOT_ROUTINE_KEEP_RUNS = 20;
export const HUBBOT_ROUTINE_MAX_RUNS_LIMIT = 100;

export interface HubBotRoutineRunPublic {
  id: number;
  routine_id: number;
  trigger: HubBotRoutineTrigger;
  status: HubBotRoutineRunStatus;
  notified: boolean;
  actions: string[];
  summary: string;
  started_at: number;
  finished_at: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  tool_calls: number | null;
  duration_ms: number | null;
  provider: string | null;
  model: string | null;
  cost_usd: number | null;
  cost_status: string | null;
  slot_key?: string | null;
  timed_out: boolean;
  partial_result: boolean;
  side_effect_state: HubBotRoutineSideEffectState;
  has_side_effects: boolean | null;
  side_effect_actions: string[];
}

export interface HubBotRoutinePublic {
  id: number;
  title: string;
  prompt: string;
  schedule_kind: HubBotRoutineScheduleKind;
  interval_minutes: number;
  time_of_day: string;
  days_of_week: number[];
  timezone: string;
  notify_policy: HubBotRoutineNotifyPolicy;
  allow_bot_outreach: boolean;
  quiet_hours_start: string;
  quiet_hours_end: string;
  enabled: boolean;
  report_room_id: string;
  is_daily_briefing: boolean;
  retry_count: number;
  next_run_at: number;
  last_run_at: number;
  last_status: HubBotRoutineLastStatus;
  last_summary: string;
  run_count: number;
  consecutive_failures: number;
  created_at: number;
  updated_at: number;
  recent_runs: HubBotRoutineRunPublic[];
  /** Set only on rows returned by `claimDueRoutines()`: `schedule:<id>:<pre-claim next_run_at>`. */
  claimed_slot_key?: string;
}

export interface CreateHubBotRoutineInput {
  title?: unknown;
  prompt?: unknown;
  schedule_kind?: unknown;
  interval_minutes?: unknown;
  time_of_day?: unknown;
  days_of_week?: unknown;
  timezone?: unknown;
  notify_policy?: unknown;
  allow_bot_outreach?: unknown;
  quiet_hours_start?: unknown;
  quiet_hours_end?: unknown;
  enabled?: unknown;
  report_room_id?: unknown;
}

export interface UpdateHubBotRoutineInput {
  title?: unknown;
  prompt?: unknown;
  schedule_kind?: unknown;
  interval_minutes?: unknown;
  time_of_day?: unknown;
  days_of_week?: unknown;
  timezone?: unknown;
  notify_policy?: unknown;
  allow_bot_outreach?: unknown;
  quiet_hours_start?: unknown;
  quiet_hours_end?: unknown;
  enabled?: unknown;
  report_room_id?: unknown;
  is_daily_briefing?: unknown;
  /** Explicit override (ops/testing only); normally derived from the schedule. */
  next_run_at?: unknown;
}

export interface RecordRoutineRunInput {
  trigger?: HubBotRoutineTrigger;
  status: HubBotRoutineRunStatus;
  notified?: boolean;
  actions?: string[];
  summary?: string;
  started_at?: number;
  finished_at?: number;
  receipt?: unknown;
  input_tokens?: unknown;
  output_tokens?: unknown;
  total_tokens?: unknown;
  tool_calls?: unknown;
  duration_ms?: unknown;
  provider?: unknown;
  model?: unknown;
  cost_usd?: unknown;
  cost_status?: unknown;
  /** Durable idempotency key; blank/absent means "never deduplicate". */
  slot_key?: string | null;
  timed_out?: boolean;
  partial_result?: boolean;
  /** Explicitly confirmed side-effect flag; omitted/undefined always fails closed (no early auto-retry). */
  has_side_effects?: boolean;
  side_effect_actions?: string[];
}

/** The schedule subset `computeNextRunAt` needs (a routine row qualifies). */
export interface HubBotRoutineScheduleSpec {
  schedule_kind: HubBotRoutineScheduleKind;
  interval_minutes: number;
  time_of_day: string;
  days_of_week: number[];
  timezone: string;
  quiet_hours_start: string;
  quiet_hours_end: string;
}

export class HubBotRoutinesError extends Error {
  constructor(
    message: string,
    readonly status: number = 400,
    readonly code: string = "invalid_request",
  ) {
    super(message);
    this.name = "HubBotRoutinesError";
  }
}

interface HubBotRoutineRow {
  id: number;
  title: string;
  prompt: string;
  schedule_kind: string;
  interval_minutes: number;
  time_of_day: string;
  days_of_week_json: string;
  timezone: string;
  notify_policy: string;
  allow_bot_outreach: number;
  quiet_hours_start: string;
  quiet_hours_end: string;
  enabled: number;
  report_room_id: string;
  is_daily_briefing?: number;
  retry_count?: number;
  next_run_at: number;
  last_run_at: number;
  last_status: string;
  last_summary: string;
  run_count: number;
  consecutive_failures: number;
  created_at: number;
  updated_at: number;
}

interface HubBotRoutineRunRow {
  id: number;
  routine_id: number;
  trigger: string;
  status: string;
  notified: number;
  actions_json: string;
  summary: string;
  started_at: number;
  finished_at: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  tool_calls: number | null;
  duration_ms: number | null;
  provider: string | null;
  model: string | null;
  cost_usd: number | null;
  cost_status: string | null;
  slot_key: string | null;
  timed_out: number;
  partial_result: number;
  has_side_effects: number | null;
  side_effect_state: string;
  side_effect_actions_json: string;
  retry_skipped_reason: string;
  persistent_alert_dedup_key: string;
  persistent_alert_pending: number;
  persistent_alert_consecutive_failures: number;
}

interface NormalizedRoutineUsageReceipt {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  tool_calls: number | null;
  duration_ms: number | null;
  provider: string | null;
  model: string | null;
  cost_usd: number | null;
  cost_status: string | null;
}

const HUBBOT_ROUTINE_USAGE_COLUMNS = Object.freeze([
  "input_tokens",
  "output_tokens",
  "total_tokens",
  "tool_calls",
  "duration_ms",
  "provider",
  "model",
  "cost_usd",
  "cost_status",
] as const);

const HUBBOT_ROUTINE_RUN_SELECT_COLUMNS = "id, routine_id, trigger, status, notified, actions_json, summary, started_at, finished_at, input_tokens, output_tokens, total_tokens, tool_calls, duration_ms, provider, model, cost_usd, cost_status, slot_key, timed_out, partial_result, has_side_effects, side_effect_state, side_effect_actions_json, retry_skipped_reason, persistent_alert_dedup_key, persistent_alert_pending, persistent_alert_consecutive_failures";

// ---------------------------------------------------------------------------
// Schema
// ---------------------------------------------------------------------------

export function ensureHubBotRoutinesSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_routines (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      prompt TEXT NOT NULL,
      schedule_kind TEXT NOT NULL DEFAULT 'interval',
      interval_minutes INTEGER NOT NULL DEFAULT 120,
      time_of_day TEXT NOT NULL DEFAULT '09:00',
      days_of_week_json TEXT NOT NULL DEFAULT '[]',
      timezone TEXT NOT NULL DEFAULT 'Asia/Seoul',
      notify_policy TEXT NOT NULL DEFAULT 'changes_only',
      allow_bot_outreach INTEGER NOT NULL DEFAULT 1,
      quiet_hours_start TEXT NOT NULL DEFAULT '',
      quiet_hours_end TEXT NOT NULL DEFAULT '',
      enabled INTEGER NOT NULL DEFAULT 1,
      report_room_id TEXT NOT NULL DEFAULT '',
      is_daily_briefing INTEGER NOT NULL DEFAULT 0,
      retry_count INTEGER NOT NULL DEFAULT 0,
      next_run_at INTEGER NOT NULL DEFAULT 0,
      last_run_at INTEGER NOT NULL DEFAULT 0,
      last_status TEXT NOT NULL DEFAULT 'idle',
      last_summary TEXT NOT NULL DEFAULT '',
      run_count INTEGER NOT NULL DEFAULT 0,
      consecutive_failures INTEGER NOT NULL DEFAULT 0,
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_routine_runs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      routine_id INTEGER NOT NULL,
      trigger TEXT NOT NULL DEFAULT 'schedule',
      status TEXT NOT NULL,
      notified INTEGER NOT NULL DEFAULT 0,
      actions_json TEXT NOT NULL DEFAULT '[]',
      summary TEXT NOT NULL DEFAULT '',
      started_at INTEGER NOT NULL,
      finished_at INTEGER NOT NULL
    )
  `);
  const runColumns = new Set(
    (db.query("PRAGMA table_info(hubbot_routine_runs)").all() as Array<{ name: string }>).map((row) => row.name),
  );
  const usageColumnTypes: Record<(typeof HUBBOT_ROUTINE_USAGE_COLUMNS)[number], string> = {
    input_tokens: "INTEGER",
    output_tokens: "INTEGER",
    total_tokens: "INTEGER",
    tool_calls: "INTEGER",
    duration_ms: "INTEGER",
    provider: "TEXT",
    model: "TEXT",
    cost_usd: "REAL",
    cost_status: "TEXT",
  };
  for (const column of HUBBOT_ROUTINE_USAGE_COLUMNS) {
    if (!runColumns.has(column)) {
      db.run(`ALTER TABLE hubbot_routine_runs ADD COLUMN ${column} ${usageColumnTypes[column]}`);
    }
  }
  // Nullable so legacy rows and unkeyed records stay outside the unique index.
  if (!runColumns.has("slot_key")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN slot_key TEXT");
  }
  if (!runColumns.has("timed_out")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN timed_out INTEGER NOT NULL DEFAULT 0");
  }
  if (!runColumns.has("partial_result")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN partial_result INTEGER NOT NULL DEFAULT 0");
  }
  if (!runColumns.has("has_side_effects")) {
    // Nullable so legacy/unattested rows stay NULL instead of collapsing into false.
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN has_side_effects INTEGER");
  }
  if (!runColumns.has("side_effect_state")) {
    // Additive 3-state migration: existing/legacy rows always default to 'unknown', never 'none'.
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN side_effect_state TEXT NOT NULL DEFAULT 'unknown'");
  }
  if (!runColumns.has("side_effect_actions_json")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN side_effect_actions_json TEXT NOT NULL DEFAULT '[]'");
  }
  if (!runColumns.has("retry_skipped_reason")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN retry_skipped_reason TEXT NOT NULL DEFAULT ''");
  }
  if (!runColumns.has("persistent_alert_dedup_key")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN persistent_alert_dedup_key TEXT NOT NULL DEFAULT ''");
  }
  if (!runColumns.has("persistent_alert_pending")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN persistent_alert_pending INTEGER NOT NULL DEFAULT 0");
  }
  if (!runColumns.has("persistent_alert_consecutive_failures")) {
    db.run("ALTER TABLE hubbot_routine_runs ADD COLUMN persistent_alert_consecutive_failures INTEGER NOT NULL DEFAULT 0");
  }
  db.run(
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_hubbot_routine_runs_slot_key ON hubbot_routine_runs(routine_id, slot_key) WHERE slot_key IS NOT NULL AND slot_key <> ''",
  );
  db.run(
    "CREATE INDEX IF NOT EXISTS idx_hubbot_routine_runs_pending_alert ON hubbot_routine_runs(persistent_alert_pending) WHERE persistent_alert_pending = 1",
  );
  // Idempotent migration for databases created before report_room_id existed
  // (e.g. the A1 deployment): additive column, safe to run on every boot.
  const routineColumns = new Set(
    (db.query("PRAGMA table_info(hubbot_routines)").all() as Array<{ name: string }>).map((row) => row.name),
  );
  if (!routineColumns.has("report_room_id")) {
    db.run("ALTER TABLE hubbot_routines ADD COLUMN report_room_id TEXT NOT NULL DEFAULT ''");
  }
  if (!routineColumns.has("is_daily_briefing")) {
    db.run("ALTER TABLE hubbot_routines ADD COLUMN is_daily_briefing INTEGER NOT NULL DEFAULT 0");
  }
  if (!routineColumns.has("retry_count")) {
    db.run("ALTER TABLE hubbot_routines ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0");
  }
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_routines_due ON hubbot_routines(enabled, next_run_at)");
  db.run(
    "CREATE INDEX IF NOT EXISTS idx_hubbot_routine_runs_routine ON hubbot_routine_runs(routine_id, finished_at DESC)",
  );
}

// ---------------------------------------------------------------------------
// Small validation helpers
// ---------------------------------------------------------------------------

function clipText(text: string, max: number): string {
  const value = typeof text === "string" ? text : "";
  return value.length > max ? value.slice(0, max) : value;
}

/** `HH:MM` (00:00..23:59) → `{ hour, minute }`, or `null` when invalid. */
export function parseTimeOfDay(value: unknown): { hour: number; minute: number } | null {
  if (typeof value !== "string") return null;
  const match = /^([01]?\d|2[0-3]):([0-5]\d)$/.exec(value.trim());
  if (!match) return null;
  return { hour: Number(match[1]), minute: Number(match[2]) };
}

/** Canonical `HH:MM` (zero padded) or `null` when the value is not a time. */
export function normalizeTimeOfDay(value: unknown): string | null {
  const parsed = parseTimeOfDay(value);
  if (!parsed) return null;
  return `${String(parsed.hour).padStart(2, "0")}:${String(parsed.minute).padStart(2, "0")}`;
}

export function isValidTimeZone(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: value.trim() }).format(new Date(0));
    return true;
  } catch {
    return false;
  }
}

/** Valid IANA zone, else the fallback (default `Asia/Seoul`; never throws). */
export function normalizeTimeZone(value: unknown, fallback: string = HUBBOT_ROUTINE_DEFAULT_TIMEZONE): string {
  return isValidTimeZone(value) ? String(value).trim() : fallback;
}

export function normalizeScheduleKind(value: unknown): HubBotRoutineScheduleKind {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return (HUBBOT_ROUTINE_SCHEDULE_KINDS as readonly string[]).includes(raw)
    ? raw as HubBotRoutineScheduleKind
    : "interval";
}

export function normalizeNotifyPolicy(value: unknown): HubBotRoutineNotifyPolicy {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return (HUBBOT_ROUTINE_NOTIFY_POLICIES as readonly string[]).includes(raw)
    ? raw as HubBotRoutineNotifyPolicy
    : "changes_only";
}

/**
 * Optional report destination for routine reports (Track RT1). Empty string
 * means the default `direct:hubbot` DM. Allowed destinations are `grp:<name>`,
 * `task:<digits>` and the explicit `direct:hubbot`; a foreign
 * `direct:<other-bot>` DM room or an unknown prefix fails closed with a 400
 * (Issue #209 defense-in-depth: routines must never post into arbitrary
 * rooms).
 */
export function normalizeRoutineReportRoomId(value: unknown): string {
  if (value === undefined || value === null) return "";
  if (typeof value !== "string") {
    throw new HubBotRoutinesError("report_room_id 값은 문자열이어야 합니다.", 400, "invalid_report_room_id");
  }
  const raw = value.trim();
  if (!raw) return "";
  if (raw.length > HUBBOT_ROUTINE_REPORT_ROOM_ID_MAX || /\s/.test(raw)) {
    throw new HubBotRoutinesError(
      `report_room_id는 공백 없이 ${HUBBOT_ROUTINE_REPORT_ROOM_ID_MAX}자 이내여야 합니다.`,
      400,
      "invalid_report_room_id",
    );
  }
  if (raw === "direct:hubbot") return raw;
  if (raw.startsWith("grp:") && raw.length > "grp:".length) return raw;
  if (raw.startsWith("task:") && /^\d+$/.test(raw.slice("task:".length))) return raw;
  throw new HubBotRoutinesError(
    `report_room_id는 grp:<이름>, task:<번호> 또는 direct:hubbot만 허용됩니다: ${clipText(raw, 40)}`,
    400,
    "invalid_report_room_id",
  );
}

export function clampRoutineIntervalMinutes(value: unknown): number {
  if (value === undefined || value === null || value === "") return HUBBOT_ROUTINE_INTERVAL_DEFAULT_MINUTES;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return HUBBOT_ROUTINE_INTERVAL_DEFAULT_MINUTES;
  return Math.min(
    HUBBOT_ROUTINE_INTERVAL_MAX_MINUTES,
    Math.max(HUBBOT_ROUTINE_INTERVAL_MIN_MINUTES, Math.round(num)),
  );
}

const WEEKDAY_ALIASES: Record<string, number> = {
  sun: 0, sunday: 0, 일: 0, 일요일: 0,
  mon: 1, monday: 1, 월: 1, 월요일: 1,
  tue: 2, tues: 2, tuesday: 2, 화: 2, 화요일: 2,
  wed: 3, wednesday: 3, 수: 3, 수요일: 3,
  thu: 4, thur: 4, thurs: 4, thursday: 4, 목: 4, 목요일: 4,
  fri: 5, friday: 5, 금: 5, 금요일: 5,
  sat: 6, saturday: 6, 토: 6, 토요일: 6,
};

/**
 * Lenient weekday parsing: numbers (`0..6`, Sunday = 0), English names
 * (`mon`), Korean names (`월`) and numeric strings (`"1"`) all work. Returns a
 * sorted, unique array. `null` means "not provided".
 */
export function parseDaysOfWeekInput(value: unknown): number[] | null {
  if (value === undefined || value === null) return null;
  const tokens: unknown[] = Array.isArray(value)
    ? value
    : typeof value === "string"
      ? value.split(/[\s,;/|]+/).filter(Boolean)
      : typeof value === "number"
        ? [value]
        : [];
  if (!tokens.length) return null;
  const out = new Set<number>();
  for (const token of tokens) {
    if (typeof token === "number" && Number.isInteger(token) && token >= 0 && token <= 6) {
      out.add(token);
      continue;
    }
    const raw = typeof token === "string" ? token.trim().toLowerCase() : String(token ?? "").trim();
    if (!raw) continue;
    if (/^[0-6]$/.test(raw)) {
      out.add(Number(raw));
      continue;
    }
    const alias = WEEKDAY_ALIASES[raw] ?? WEEKDAY_ALIASES[raw.replace(/요일$/, "")];
    if (alias !== undefined) {
      out.add(alias);
      continue;
    }
    throw new HubBotRoutinesError(
      `days_of_week 항목을 해석할 수 없습니다: ${clipText(raw, 40)}`,
      400,
      "invalid_days_of_week",
    );
  }
  return out.size ? [...out].sort((a, b) => a - b) : null;
}

/** Stored/API form: numbers only, sorted + unique, default Mon–Fri. */
export function normalizeDaysOfWeek(value: unknown, fallback: number[] = [...HUBBOT_ROUTINE_DEFAULT_WEEKDAYS]): number[] {
  try {
    return parseDaysOfWeekInput(value) ?? [...fallback];
  } catch {
    return [...fallback];
  }
}

// ---------------------------------------------------------------------------
// IANA timezone schedule math (pure + deterministic)
// ---------------------------------------------------------------------------

const WEEKDAY_INDEX: Record<string, number> = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
const formatterCache = new Map<string, Intl.DateTimeFormat>();

function formatterFor(timeZone: string): Intl.DateTimeFormat {
  const cached = formatterCache.get(timeZone);
  if (cached) return cached;
  const created = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    weekday: "short",
  });
  formatterCache.set(timeZone, created);
  return created;
}

interface ZonedParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  weekday: number;
}

function zonedParts(ms: number, timeZone: string): ZonedParts {
  const parts = formatterFor(timeZone).formatToParts(new Date(ms));
  const map: Record<string, string> = {};
  for (const part of parts) map[part.type] = part.value;
  return {
    year: Number(map.year),
    month: Number(map.month),
    day: Number(map.day),
    hour: Number(map.hour) % 24,
    minute: Number(map.minute),
    second: Number(map.second),
    weekday: WEEKDAY_INDEX[map.weekday ?? ""] ?? 0,
  };
}

/** Offset (ms) of the zone's wall clock versus UTC at instant `ms`. */
function zoneOffsetMs(ms: number, timeZone: string): number {
  const parts = zonedParts(ms, timeZone);
  const wallAsUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
  return wallAsUtc - Math.floor(ms / 1000) * 1000;
}

/** Local calendar wall clock (`y-m-d hh:mm`) → the UTC instant it denotes. */
function wallClockToUtcMs(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
  timeZone: string,
): number {
  const guess = Date.UTC(year, month - 1, day, hour, minute, 0);
  // Two passes converge even across a DST transition.
  let candidate = guess - zoneOffsetMs(guess, timeZone);
  candidate = guess - zoneOffsetMs(candidate, timeZone);
  return candidate;
}

function localDatePlusDays(parts: ZonedParts, days: number): { year: number; month: number; day: number } {
  const shifted = new Date(Date.UTC(parts.year, parts.month - 1, parts.day + days, 12, 0, 0));
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
  };
}


function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

function parseLocalDateStrict(dateStr: string): { year: number; month: number; day: number } | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr);
  if (!m) return null;
  const year = Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  const probe = new Date(Date.UTC(year, month - 1, day));
  if (probe.getUTCFullYear() !== year || probe.getUTCMonth() !== month - 1 || probe.getUTCDate() !== day) return null;
  return { year, month, day };
}

/** Shift a strict Gregorian `YYYY-MM-DD` calendar date by whole calendar days. */
export function shiftLocalDateStr(dateStr: string, deltaDays: number): string | null {
  const parsed = parseLocalDateStrict(dateStr);
  if (!parsed || !Number.isInteger(deltaDays)) return null;
  const shifted = new Date(Date.UTC(parsed.year, parsed.month - 1, parsed.day + deltaDays, 12, 0, 0));
  return `${shifted.getUTCFullYear().toString().padStart(4, "0")}-${pad2(shifted.getUTCMonth() + 1)}-${pad2(shifted.getUTCDate())}`;
}

function zonedMatches(ms: number, timeZone: string, year: number, month: number, day: number, hour: number, minute: number): boolean {
  const parts = zonedParts(ms, timeZone);
  return parts.year === year && parts.month === month && parts.day === day && parts.hour === hour && parts.minute === minute;
}

function exactZonedOccurrenceCandidates(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
  timeZone: string,
): number[] {
  const nominalUtc = Date.UTC(year, month - 1, day, hour, minute, 0);
  const offsets = new Set<number>();
  // Bracket both sides of the civil date/transition. Every representable UTC
  // instant for the wall-clock time is the nominal UTC minus one of these offsets.
  for (const deltaHours of [-18, -6, 0, 6, 18]) {
    try {
      offsets.add(zoneOffsetMs(nominalUtc + deltaHours * 3_600_000, timeZone));
    } catch {
      return [];
    }
  }
  const exact = new Set<number>();
  for (const offset of offsets) {
    const candidate = nominalUtc - offset;
    if (zonedMatches(candidate, timeZone, year, month, day, hour, minute)) exact.add(candidate);
  }
  return [...exact].sort((a, b) => a - b);
}

function zonedCalendarDateExists(year: number, month: number, day: number, timeZone: string): boolean {
  const nominalUtc = Date.UTC(year, month - 1, day, 12, 0, 0);
  // Probe a broad UTC bracket: date-line jumps can remove or move an entire
  // civil date, while offsets up to ±14h place the date far from nominal UTC.
  for (let ms = nominalUtc - 36 * 3_600_000; ms <= nominalUtc + 60 * 3_600_000; ms += 30 * 60_000) {
    const parts = zonedParts(ms, timeZone);
    if (parts.year === year && parts.month === month && parts.day === day) return true;
  }
  return false;
}

function nearestOffsetTransitionMs(nominalUtc: number, timeZone: string): { before: number; after: number } | null {
  const start = nominalUtc - 24 * 3_600_000;
  const end = nominalUtc + 24 * 3_600_000;
  const step = 15 * 60_000;
  let previousAt = start;
  let previousOffset = zoneOffsetMs(start, timeZone);
  let best: { before: number; after: number; distance: number } | null = null;
  for (let at = start + step; at <= end; at += step) {
    const offset = zoneOffsetMs(at, timeZone);
    if (offset !== previousOffset) {
      let lo = previousAt;
      let hi = at;
      while (hi - lo > 60_000) {
        const mid = lo + Math.floor((hi - lo) / 60_000 / 2) * 60_000;
        if (zoneOffsetMs(mid, timeZone) === previousOffset) lo = mid;
        else hi = mid;
      }
      const before = zoneOffsetMs(Math.max(start, hi - 60_000), timeZone);
      const after = zoneOffsetMs(hi, timeZone);
      const distance = Math.abs(hi - nominalUtc);
      if (!best || distance < best.distance) best = { before, after, distance };
    }
    previousAt = at;
    previousOffset = offset;
  }
  return best ? { before: best.before, after: best.after } : null;
}

function resolveZonedWallClockOccurrenceInner(
  localDate: string,
  timeOfDay: string,
  timeZone: string,
  depth: number,
): number | null {
  const date = parseLocalDateStrict(localDate);
  const time = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(timeOfDay);
  if (!date || !time || depth > 2) return null;
  const hour = Number(time[1]);
  const minute = Number(time[2]);
  try {
    formatterFor(timeZone);
    zonedParts(Date.UTC(date.year, date.month - 1, date.day, 12), timeZone);
  } catch {
    return null;
  }
  const exact = exactZonedOccurrenceCandidates(date.year, date.month, date.day, hour, minute, timeZone);
  if (exact.length) {
    // Fall-back ambiguities resolve to the earliest exact UTC instant exactly once.
    return exact[0];
  }
  if (!zonedCalendarDateExists(date.year, date.month, date.day, timeZone)) {
    // Entirely skipped calendar dates (for example Pacific/Apia 2011-12-30)
    // are omissions, not occurrences shifted onto a neighboring date.
    return null;
  }
  const nominalUtc = Date.UTC(date.year, date.month - 1, date.day, hour, minute, 0);
  const transition = nearestOffsetTransitionMs(nominalUtc, timeZone);
  const deltaMs = transition ? transition.after - transition.before : 0;
  if (!transition || deltaMs <= 0 || deltaMs % 60_000 !== 0) return null;
  // Non-existent spring-forward wall time: move forward by the verified local
  // offset delta (never backward), preserving the intended elapsed duration.
  const shiftedMinutes = hour * 60 + minute + deltaMs / 60_000;
  const dayShift = Math.floor(shiftedMinutes / 1440);
  const minuteOfDay = ((shiftedMinutes % 1440) + 1440) % 1440;
  const shiftedDate = shiftLocalDateStr(localDate, dayShift);
  if (!shiftedDate) return null;
  const nextTime = `${pad2(Math.floor(minuteOfDay / 60))}:${pad2(minuteOfDay % 60)}`;
  return resolveZonedWallClockOccurrenceInner(shiftedDate, nextTime, timeZone, depth + 1);
}

/**
 * Resolve one local calendar date + wall-clock time in an IANA zone to the
 * canonical UTC ISO instant used for recurring-series occurrence keys.
 * Ambiguous folds choose the earliest exact UTC instant; spring-forward gaps
 * shift forward by the measured offset delta; wholly skipped dates return null.
 */
export function resolveZonedWallClockOccurrence(localDate: string, timeOfDay: string, timeZone: string): string | null {
  const resolved = resolveZonedWallClockOccurrenceInner(localDate, timeOfDay, timeZone, 0);
  return resolved === null ? null : new Date(resolved).toISOString();
}

function minutesOfDay(parts: ZonedParts): number {
  return parts.hour * 60 + parts.minute;
}

/**
 * Next execution instant strictly after `fromMs`.
 *  - `interval`: `fromMs + interval_minutes * 60_000`
 *  - `daily`: next upcoming `time_of_day` in `timezone`
 *  - `weekly`: next upcoming weekday in `days_of_week` at `time_of_day`
 */
export function computeNextRunAt(spec: HubBotRoutineScheduleSpec, fromMs: number): number {
  const from = Number.isFinite(fromMs) ? fromMs : Date.now();
  const kind = normalizeScheduleKind(spec?.schedule_kind);
  const timeZone = normalizeTimeZone(spec?.timezone);
  if (kind === "interval") {
    return from + clampRoutineIntervalMinutes(spec?.interval_minutes) * 60_000;
  }
  const time = parseTimeOfDay(spec?.time_of_day) ?? parseTimeOfDay(HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY)!;
  const days = kind === "weekly"
    ? normalizeDaysOfWeek(spec?.days_of_week)
    : [];
  const base = zonedParts(from, timeZone);
  for (let offset = 0; offset <= 14; offset += 1) {
    const date = localDatePlusDays(base, offset);
    const weekday = new Date(Date.UTC(date.year, date.month - 1, date.day)).getUTCDay();
    if (kind === "weekly" && !days.includes(weekday)) continue;
    const candidate = wallClockToUtcMs(date.year, date.month, date.day, time.hour, time.minute, timeZone);
    if (candidate > from) return candidate;
  }
  // Unreachable for valid kinds; keep the scheduler forward-moving regardless.
  return from + 24 * 60 * 60_000;
}

/**
 * True when `nowMs` falls inside the local quiet window. Both bounds must be
 * valid `HH:MM` and different. Wrap-around windows (`23:00` → `07:00`) and
 * midnight anchors (`00:00` → `07:00`) are both supported.
 */
export function isInQuietHours(
  nowMs: number,
  startHHMM: string,
  endHHMM: string,
  timeZone: string,
): boolean {
  const start = parseTimeOfDay(startHHMM);
  const end = parseTimeOfDay(endHHMM);
  if (!start || !end) return false;
  const startMinutes = start.hour * 60 + start.minute;
  const endMinutes = end.hour * 60 + end.minute;
  if (startMinutes === endMinutes) return false;
  const now = minutesOfDay(zonedParts(Number.isFinite(nowMs) ? nowMs : Date.now(), normalizeTimeZone(timeZone)));
  if (startMinutes < endMinutes) return now >= startMinutes && now < endMinutes;
  // Overnight window: [... start → 24:00) ∪ [00:00 → end ...)
  return now >= startMinutes || now < endMinutes;
}

/** Next instant the quiet window closes (strictly after `nowMs`). */
export function nextQuietHoursEnd(nowMs: number, endHHMM: string, timeZone: string): number {
  const from = Number.isFinite(nowMs) ? nowMs : Date.now();
  const end = parseTimeOfDay(endHHMM);
  if (!end) return from;
  const tz = normalizeTimeZone(timeZone);
  const base = zonedParts(from, tz);
  for (let offset = 0; offset <= 3; offset += 1) {
    const date = localDatePlusDays(base, offset);
    const candidate = wallClockToUtcMs(date.year, date.month, date.day, end.hour, end.minute, tz);
    if (candidate > from) return candidate;
  }
  return from;
}

/** Korean schedule label: `2시간마다`, `매일 09:00 (Asia/Seoul)`, `매주 월·수 09:00`. */
export function describeRoutineSchedule(spec: HubBotRoutineScheduleSpec): string {
  const kind = normalizeScheduleKind(spec?.schedule_kind);
  const timeZone = normalizeTimeZone(spec?.timezone);
  if (kind === "interval") {
    const minutes = clampRoutineIntervalMinutes(spec?.interval_minutes);
    if (minutes % 1440 === 0) return `${minutes / 1440}일마다`;
    if (minutes % 60 === 0) return `${minutes / 60}시간마다`;
    return `${minutes}분마다`;
  }
  const time = normalizeTimeOfDay(spec?.time_of_day) ?? HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY;
  if (kind === "daily") return `매일 ${time} (${timeZone})`;
  const days = normalizeDaysOfWeek(spec?.days_of_week);
  const labels = ["일", "월", "화", "수", "목", "금", "토"];
  return `매주 ${days.map((day) => labels[day] ?? "?").join("·")} ${time} (${timeZone})`;
}

export function hubBotRoutineMaxRetries(): number {
  const raw = (process.env.HUBBOT_ROUTINE_RETRY_MAX ?? "").trim();
  if (!raw) return HUBBOT_ROUTINE_MAX_RETRIES_DEFAULT;
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 0) return HUBBOT_ROUTINE_MAX_RETRIES_DEFAULT;
  return Math.min(10, parsed);
}

export function hubBotRoutineRetryBaseMs(): number {
  const raw = (process.env.HUBBOT_ROUTINE_RETRY_BASE_MS ?? "").trim();
  if (!raw) return HUBBOT_ROUTINE_RETRY_BASE_MS_DEFAULT;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed) || parsed < 100) return HUBBOT_ROUTINE_RETRY_BASE_MS_DEFAULT;
  return Math.trunc(parsed);
}

/** Canonical `YYYY-MM-DD` local calendar date for a timestamp in `timeZone`. */
export function formatRoutineLocalDate(ms: number, timeZone: string): string {
  const stamp = Number.isFinite(ms) ? ms : Date.now();
  const parts = zonedParts(stamp, normalizeTimeZone(timeZone));
  return `${String(parts.year).padStart(4, "0")}-${pad2(parts.month)}-${pad2(parts.day)}`;
}

/** Human-readable `next_run_at` in the routine's own timezone. */
export function formatRoutineNextRun(nextRunAt: number, timeZone: string): string {
  const ms = Number(nextRunAt);
  if (!Number.isFinite(ms) || ms <= 0) return "대기 없음 (중지됨)";
  try {
    return new Intl.DateTimeFormat("ko-KR", {
      timeZone: normalizeTimeZone(timeZone),
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date(ms));
  } catch {
    return new Date(ms).toISOString();
  }
}

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

function asBoolean(value: unknown, fallback: boolean): boolean {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  if (typeof value === "string") {
    const raw = value.trim().toLowerCase();
    if (["1", "true", "yes", "on", "y"].includes(raw)) return true;
    if (["0", "false", "no", "off", "n"].includes(raw)) return false;
  }
  return fallback;
}

function requireText(value: unknown, field: string, max: number): string {
  const text = typeof value === "string" ? value.trim() : "";
  if (!text) throw new HubBotRoutinesError(`${field} 값이 필요합니다.`, 400, "invalid_input");
  if (text.length > max) {
    throw new HubBotRoutinesError(`${field} 값은 ${max}자 이내여야 합니다.`, 400, "invalid_input");
  }
  return text;
}

function requireQuietHours(value: unknown): string {
  if (value === undefined || value === null) return "";
  if (typeof value !== "string") {
    throw new HubBotRoutinesError("quiet_hours 값은 HH:MM 형식이어야 합니다.", 400, "invalid_quiet_hours");
  }
  const raw = value.trim();
  if (!raw) return "";
  const normalized = normalizeTimeOfDay(raw);
  if (!normalized) {
    throw new HubBotRoutinesError(`quiet_hours 값이 올바르지 않습니다: ${clipText(raw, 20)}`, 400, "invalid_quiet_hours");
  }
  return normalized;
}

function requireScheduleKind(value: unknown): HubBotRoutineScheduleKind {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (!raw) return "interval";
  if (!(HUBBOT_ROUTINE_SCHEDULE_KINDS as readonly string[]).includes(raw)) {
    throw new HubBotRoutinesError(
      `schedule_kind는 interval, daily, weekly 중 하나여야 합니다.`,
      400,
      "invalid_schedule_kind",
    );
  }
  return raw as HubBotRoutineScheduleKind;
}

function requireNotifyPolicy(value: unknown): HubBotRoutineNotifyPolicy {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (!raw) return "changes_only";
  if (!(HUBBOT_ROUTINE_NOTIFY_POLICIES as readonly string[]).includes(raw)) {
    throw new HubBotRoutinesError(
      "notify_policy는 changes_only, always, on_blocker, briefing 중 하나여야 합니다.",
      400,
      "invalid_notify_policy",
    );
  }
  return raw as HubBotRoutineNotifyPolicy;
}

function requireTimeOfDay(value: unknown): string {
  if (value === undefined || value === null || value === "") return HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY;
  const normalized = normalizeTimeOfDay(value);
  if (!normalized) {
    throw new HubBotRoutinesError("time_of_day 값은 HH:MM (00:00~23:59) 형식이어야 합니다.", 400, "invalid_time_of_day");
  }
  return normalized;
}

function parseStoredDays(raw: string): number[] {
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map((value) => Number(value))
      .filter((value) => Number.isInteger(value) && value >= 0 && value <= 6)
      .sort((a, b) => a - b);
  } catch {
    return [];
  }
}

function parseStoredActions(raw: string): string[] {
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((entry): entry is string => typeof entry === "string");
  } catch {
    return [];
  }
}

function usageNonNegativeInteger(value: unknown): number | null {
  const numeric = typeof value === "number" ? value : (typeof value === "string" && value.trim() !== "" ? Number(value) : Number.NaN);
  if (!Number.isSafeInteger(numeric) || numeric < 0) return null;
  return numeric;
}

function usageText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function normalizeRoutineUsageReceipt(run: RecordRoutineRunInput): NormalizedRoutineUsageReceipt {
  const nested = run.receipt && typeof run.receipt === "object" && !Array.isArray(run.receipt)
    ? run.receipt as Record<string, unknown>
    : null;
  const malformedNested = run.receipt !== undefined && run.receipt !== null && nested === null;
  const flatPresent = HUBBOT_ROUTINE_USAGE_COLUMNS.some((column) => {
    const value = run[column];
    return value !== undefined && value !== null && !(typeof value === "string" && value.trim() === "");
  });
  const present = nested !== null || malformedNested || flatPresent;
  const source: Record<string, unknown> = nested ?? {};
  const valueOf = (column: (typeof HUBBOT_ROUTINE_USAGE_COLUMNS)[number]): unknown =>
    source[column] !== undefined ? source[column] : run[column];
  if (!present) {
    return {
      input_tokens: null,
      output_tokens: null,
      total_tokens: null,
      tool_calls: null,
      duration_ms: null,
      provider: null,
      model: null,
      cost_usd: null,
      cost_status: null,
    };
  }
  const rawCost = valueOf("cost_usd");
  const costValue = typeof rawCost === "number" ? rawCost : (typeof rawCost === "string" && rawCost.trim() !== "" ? Number(rawCost) : Number.NaN);
  const rawCostStatus = valueOf("cost_status");
  const costStatus = typeof rawCostStatus === "string" ? rawCostStatus.trim().toLowerCase() : "";
  const validKnownCost = costStatus === "known" && Number.isFinite(costValue) && costValue >= 0;
  return {
    input_tokens: usageNonNegativeInteger(valueOf("input_tokens")),
    output_tokens: usageNonNegativeInteger(valueOf("output_tokens")),
    total_tokens: usageNonNegativeInteger(valueOf("total_tokens")),
    tool_calls: usageNonNegativeInteger(valueOf("tool_calls")),
    duration_ms: usageNonNegativeInteger(valueOf("duration_ms")),
    provider: usageText(valueOf("provider")),
    model: usageText(valueOf("model")),
    cost_usd: validKnownCost ? costValue : null,
    cost_status: validKnownCost ? "known" : "unknown",
  };
}

function normalizeSideEffectState(value: unknown): HubBotRoutineSideEffectState {
  if (value === "present") return "present";
  if (value === "none") return "none";
  return "unknown";
}

function sideEffectStateToHasSideEffects(state: HubBotRoutineSideEffectState): boolean | null {
  if (state === "present") return true;
  if (state === "none") return false;
  return null;
}

function rowToRunPublic(row: HubBotRoutineRunRow): HubBotRoutineRunPublic {
  const sideEffectState = normalizeSideEffectState(row.side_effect_state);
  return {
    id: row.id,
    routine_id: row.routine_id,
    trigger: row.trigger === "manual" ? "manual" : "schedule",
    status: (["ok", "silent", "error"] as readonly string[]).includes(row.status)
      ? row.status as HubBotRoutineRunStatus
      : "error",
    notified: Boolean(row.notified),
    actions: parseStoredActions(row.actions_json),
    summary: row.summary ?? "",
    started_at: Number(row.started_at) || 0,
    finished_at: Number(row.finished_at) || 0,
    input_tokens: row.input_tokens == null ? null : Number(row.input_tokens),
    output_tokens: row.output_tokens == null ? null : Number(row.output_tokens),
    total_tokens: row.total_tokens == null ? null : Number(row.total_tokens),
    tool_calls: row.tool_calls == null ? null : Number(row.tool_calls),
    duration_ms: row.duration_ms == null ? null : Number(row.duration_ms),
    provider: row.provider ?? null,
    model: row.model ?? null,
    cost_usd: row.cost_usd == null ? null : Number(row.cost_usd),
    cost_status: row.cost_status ?? null,
    slot_key: row.slot_key ?? null,
    timed_out: Boolean(row.timed_out),
    partial_result: Boolean(row.partial_result),
    side_effect_state: sideEffectState,
    has_side_effects: sideEffectStateToHasSideEffects(sideEffectState),
    side_effect_actions: parseStoredActions(row.side_effect_actions_json ?? "[]"),
  };
}

export interface ListRoutinesOptions {
  includeRuns?: boolean;
  runsLimit?: number;
  enabledOnly?: boolean;
}

export class HubBotRoutinesStore {
  private readonly hasSideEffectsNullable: boolean;
  private readonly enqueuePersistentFailureAlertInTx?: EnqueuePersistentRoutineFailureAlertInTx;

  constructor(
    private readonly db: Database,
    options: HubBotRoutinesStoreOptions = {},
  ) {
    ensureHubBotRoutinesSchema(db);
    this.enqueuePersistentFailureAlertInTx = options.enqueuePersistentFailureAlertInTx;
    const runCols = db.query("PRAGMA table_info(hubbot_routine_runs)").all() as Array<{ name: string; notnull: number }>;
    const hasSideEffectsCol = runCols.find((col) => col.name === "has_side_effects");
    this.hasSideEffectsNullable = hasSideEffectsCol ? Number(hasSideEffectsCol.notnull) === 0 : true;
  }

  // -- reads -------------------------------------------------------------

  private runRows(routineId: number, limit: number): HubBotRoutineRunPublic[] {
    const safeLimit = Math.min(
      HUBBOT_ROUTINE_MAX_RUNS_LIMIT,
      Math.max(1, Math.round(Number.isFinite(limit) ? limit : HUBBOT_ROUTINE_KEEP_RUNS)),
    );
    const rows = this.db.query(
      `SELECT ${HUBBOT_ROUTINE_RUN_SELECT_COLUMNS}
       FROM hubbot_routine_runs WHERE routine_id = ?
       ORDER BY finished_at DESC, id DESC LIMIT ?`,
    ).all(routineId, safeLimit) as HubBotRoutineRunRow[];
    return rows.map(rowToRunPublic);
  }

  private rowToPublic(row: HubBotRoutineRow, runs: HubBotRoutineRunPublic[]): HubBotRoutinePublic {
    const days = parseStoredDays(row.days_of_week_json);
    return {
      id: row.id,
      title: row.title,
      prompt: row.prompt,
      schedule_kind: normalizeScheduleKind(row.schedule_kind),
      interval_minutes: clampRoutineIntervalMinutes(row.interval_minutes),
      time_of_day: normalizeTimeOfDay(row.time_of_day) ?? HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY,
      days_of_week: days,
      timezone: normalizeTimeZone(row.timezone),
      notify_policy: normalizeNotifyPolicy(row.notify_policy),
      allow_bot_outreach: Boolean(row.allow_bot_outreach),
      quiet_hours_start: normalizeTimeOfDay(row.quiet_hours_start) ?? "",
      quiet_hours_end: normalizeTimeOfDay(row.quiet_hours_end) ?? "",
      enabled: Boolean(row.enabled),
      report_room_id: row.report_room_id ?? "",
      is_daily_briefing: Boolean(row.is_daily_briefing),
      retry_count: Math.max(0, Number(row.retry_count) || 0),
      next_run_at: Number(row.next_run_at) || 0,
      last_run_at: Number(row.last_run_at) || 0,
      last_status: (["idle", "running", "ok", "silent", "error"] as readonly string[]).includes(row.last_status)
        ? row.last_status as HubBotRoutineLastStatus
        : "idle",
      last_summary: row.last_summary ?? "",
      run_count: Number(row.run_count) || 0,
      consecutive_failures: Number(row.consecutive_failures) || 0,
      created_at: Number(row.created_at) || 0,
      updated_at: Number(row.updated_at) || 0,
      recent_runs: runs,
    };
  }

  private getRow(id: number): HubBotRoutineRow | null {
    const row = this.db.query(
      `SELECT * FROM hubbot_routines WHERE id = ?`,
    ).get(id) as HubBotRoutineRow | null;
    return row ?? null;
  }

  listRoutines(options: ListRoutinesOptions = {}): HubBotRoutinePublic[] {
    const includeRuns = options.includeRuns === true;
    const runsLimit = options.runsLimit ?? HUBBOT_ROUTINE_KEEP_RUNS;
    const where = options.enabledOnly === true ? "WHERE enabled = 1" : "";
    const rows = this.db.query(
      `SELECT * FROM hubbot_routines ${where} ORDER BY enabled DESC, next_run_at ASC, id ASC`,
    ).all() as HubBotRoutineRow[];
    return rows.map((row) => this.rowToPublic(row, includeRuns ? this.runRows(row.id, runsLimit) : []));
  }

  getRoutine(id: number, includeRuns = false): HubBotRoutinePublic | null {
    const row = this.getRow(Number(id));
    if (!row) return null;
    return this.rowToPublic(row, includeRuns ? this.runRows(row.id, HUBBOT_ROUTINE_KEEP_RUNS) : []);
  }

  // -- writes ------------------------------------------------------------

  createRoutine(
    input: CreateHubBotRoutineInput,
    now: number = Date.now(),
    defaultTimezone?: string,
  ): HubBotRoutinePublic {
    const stamp = Number.isFinite(now) ? now : Date.now();
    const title = requireText(input.title, "title", HUBBOT_ROUTINE_TITLE_MAX);
    const prompt = requireText(input.prompt, "prompt", HUBBOT_ROUTINE_PROMPT_MAX);
    const scheduleKind = requireScheduleKind(input.schedule_kind);
    const intervalMinutes = clampRoutineIntervalMinutes(input.interval_minutes);
    const timeOfDay = requireTimeOfDay(input.time_of_day);
    const parsedDays = parseDaysOfWeekInput(input.days_of_week);
    const days = scheduleKind === "weekly"
      ? (parsedDays ?? [...HUBBOT_ROUTINE_DEFAULT_WEEKDAYS])
      : (parsedDays ?? []);
    const timezone = normalizeTimeZone(input.timezone, defaultTimezone || HUBBOT_ROUTINE_DEFAULT_TIMEZONE);
    const notifyPolicy = requireNotifyPolicy(input.notify_policy);
    const allowOutreach = asBoolean(input.allow_bot_outreach, true);
    const quietStart = requireQuietHours(input.quiet_hours_start);
    const quietEnd = requireQuietHours(input.quiet_hours_end);
    const enabled = asBoolean(input.enabled, true);
    const reportRoomId = normalizeRoutineReportRoomId(input.report_room_id);
    const isDailyBriefing = asBoolean(input.is_daily_briefing, false);
    const schedule: HubBotRoutineScheduleSpec = {
      schedule_kind: scheduleKind,
      interval_minutes: intervalMinutes,
      time_of_day: timeOfDay,
      days_of_week: days,
      timezone,
      quiet_hours_start: quietStart,
      quiet_hours_end: quietEnd,
    };
    const nextRunAt = enabled ? computeNextRunAt(schedule, stamp) : 0;
    const result = this.db.run(
      `INSERT INTO hubbot_routines (
        title, prompt, schedule_kind, interval_minutes, time_of_day, days_of_week_json, timezone,
        notify_policy, allow_bot_outreach, quiet_hours_start, quiet_hours_end, enabled,
        report_room_id, is_daily_briefing, retry_count,
        next_run_at, last_run_at, last_status, last_summary, run_count, consecutive_failures,
        created_at, updated_at
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 'idle', '', 0, 0, ?, ?)`,
      [
        title,
        prompt,
        scheduleKind,
        intervalMinutes,
        timeOfDay,
        JSON.stringify(days),
        timezone,
        notifyPolicy,
        allowOutreach ? 1 : 0,
        quietStart,
        quietEnd,
        enabled ? 1 : 0,
        reportRoomId,
        isDailyBriefing ? 1 : 0,
        nextRunAt,
        stamp,
        stamp,
      ],
    );
    const id = Number(result.lastInsertRowid);
    return this.getRoutine(id, true)!;
  }

  updateRoutine(id: number, patch: UpdateHubBotRoutineInput, now: number = Date.now()): HubBotRoutinePublic {
    const row = this.getRow(Number(id));
    if (!row) throw new HubBotRoutinesError(`루틴 #${id}을(를) 찾을 수 없습니다.`, 404, "not_found");
    const stamp = Number.isFinite(now) ? now : Date.now();

    const title = patch.title === undefined ? row.title : requireText(patch.title, "title", HUBBOT_ROUTINE_TITLE_MAX);
    const prompt = patch.prompt === undefined
      ? row.prompt
      : requireText(patch.prompt, "prompt", HUBBOT_ROUTINE_PROMPT_MAX);
    const scheduleKind = patch.schedule_kind === undefined
      ? normalizeScheduleKind(row.schedule_kind)
      : requireScheduleKind(patch.schedule_kind);
    const intervalMinutes = patch.interval_minutes === undefined
      ? clampRoutineIntervalMinutes(row.interval_minutes)
      : clampRoutineIntervalMinutes(patch.interval_minutes);
    const timeOfDay = patch.time_of_day === undefined
      ? (normalizeTimeOfDay(row.time_of_day) ?? HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY)
      : requireTimeOfDay(patch.time_of_day);
    const parsedDays = patch.days_of_week === undefined ? undefined : parseDaysOfWeekInput(patch.days_of_week);
    const storedDays = parseStoredDays(row.days_of_week_json);
    const baseDays = parsedDays ?? (storedDays.length ? storedDays : (scheduleKind === "weekly" ? [...HUBBOT_ROUTINE_DEFAULT_WEEKDAYS] : []));
    const days = scheduleKind === "weekly"
      ? (baseDays.length ? baseDays : [...HUBBOT_ROUTINE_DEFAULT_WEEKDAYS])
      : baseDays;
    const timezone = patch.timezone === undefined ? normalizeTimeZone(row.timezone) : normalizeTimeZone(patch.timezone);
    const notifyPolicy = patch.notify_policy === undefined
      ? normalizeNotifyPolicy(row.notify_policy)
      : requireNotifyPolicy(patch.notify_policy);
    const allowOutreach = patch.allow_bot_outreach === undefined
      ? Boolean(row.allow_bot_outreach)
      : asBoolean(patch.allow_bot_outreach, Boolean(row.allow_bot_outreach));
    const quietStart = patch.quiet_hours_start === undefined
      ? (normalizeTimeOfDay(row.quiet_hours_start) ?? "")
      : requireQuietHours(patch.quiet_hours_start);
    const quietEnd = patch.quiet_hours_end === undefined
      ? (normalizeTimeOfDay(row.quiet_hours_end) ?? "")
      : requireQuietHours(patch.quiet_hours_end);
    const enabled = patch.enabled === undefined ? Boolean(row.enabled) : asBoolean(patch.enabled, Boolean(row.enabled));
    const reportRoomId = patch.report_room_id === undefined
      ? (row.report_room_id ?? "")
      : normalizeRoutineReportRoomId(patch.report_room_id);
    const isDailyBriefing = patch.is_daily_briefing === undefined
      ? Boolean(row.is_daily_briefing)
      : asBoolean(patch.is_daily_briefing, Boolean(row.is_daily_briefing));

    const schedule: HubBotRoutineScheduleSpec = {
      schedule_kind: scheduleKind,
      interval_minutes: intervalMinutes,
      time_of_day: timeOfDay,
      days_of_week: days,
      timezone,
      quiet_hours_start: quietStart,
      quiet_hours_end: quietEnd,
    };
    let nextRunAt: number;
    const explicitNext = Number(patch.next_run_at);
    if (patch.next_run_at !== undefined && Number.isFinite(explicitNext) && explicitNext >= 0) {
      nextRunAt = enabled ? Math.round(explicitNext) : 0;
    } else if (!enabled) {
      nextRunAt = 0;
    } else if (!Boolean(row.enabled) || Number(row.next_run_at) <= 0) {
      // Resuming a paused routine always schedules a fresh future run.
      nextRunAt = computeNextRunAt(schedule, stamp);
    } else {
      nextRunAt = computeNextRunAt(schedule, stamp);
    }

    this.db.run(
      `UPDATE hubbot_routines SET
        title = ?, prompt = ?, schedule_kind = ?, interval_minutes = ?, time_of_day = ?,
        days_of_week_json = ?, timezone = ?, notify_policy = ?, allow_bot_outreach = ?,
        quiet_hours_start = ?, quiet_hours_end = ?, enabled = ?, report_room_id = ?, is_daily_briefing = ?,
        next_run_at = ?, updated_at = ?
       WHERE id = ?`,
      [
        title,
        prompt,
        scheduleKind,
        intervalMinutes,
        timeOfDay,
        JSON.stringify(days),
        timezone,
        notifyPolicy,
        allowOutreach ? 1 : 0,
        quietStart,
        quietEnd,
        enabled ? 1 : 0,
        reportRoomId,
        isDailyBriefing ? 1 : 0,
        nextRunAt,
        stamp,
        Number(id),
      ],
    );
    return this.getRoutine(Number(id), true)!;
  }

  deleteRoutine(id: number): boolean {
    const numericId = Number(id);
    if (!Number.isInteger(numericId) || numericId <= 0) return false;
    const existing = this.getRow(numericId);
    if (!existing) return false;
    this.db.run("DELETE FROM hubbot_routine_runs WHERE routine_id = ?", [numericId]);
    this.db.run("DELETE FROM hubbot_routines WHERE id = ?", [numericId]);
    return true;
  }

  /**
   * Atomically claims due routines.
   *
   * The claim immediately advances `next_run_at` and stamps `last_status =
   * 'running'` BEFORE the caller executes anything, so a slow run, a broker
   * restart or an overlapping tick can never double-fire the same routine.
   * Rows inside a quiet window are skipped and rescheduled to the window end.
   * Every write is a compare-and-swap on the `next_run_at` that was read, so a
   * row another writer already advanced is left alone.
   */
  claimDueRoutines(now: number = Date.now(), limit = 5): HubBotRoutinePublic[] {
    const stamp = Number.isFinite(now) ? now : Date.now();
    const safeLimit = Math.max(1, Math.min(20, Math.round(Number.isFinite(limit) ? limit : 5)));
    // IMMEDIATE takes the write lock before the SELECT, so no read-to-write upgrade can fail.
    return this.db.transaction(() => {
      const due = this.db.query(
        `SELECT * FROM hubbot_routines
         WHERE enabled = 1 AND next_run_at > 0 AND next_run_at <= ?
         ORDER BY next_run_at ASC, id ASC LIMIT ?`,
      ).all(stamp, safeLimit) as HubBotRoutineRow[];
      if (!due.length) return [];
      const claimed: HubBotRoutinePublic[] = [];
      for (const row of due) {
        const quietStart = normalizeTimeOfDay(row.quiet_hours_start) ?? "";
        const quietEnd = normalizeTimeOfDay(row.quiet_hours_end) ?? "";
        if (quietStart && quietEnd && quietStart !== quietEnd
          && isInQuietHours(stamp, quietStart, quietEnd, normalizeTimeZone(row.timezone))) {
          const resumeAt = Math.max(nextQuietHoursEnd(stamp, quietEnd, row.timezone), stamp + 60_000);
          this.db.run(
            "UPDATE hubbot_routines SET next_run_at = ?, updated_at = ? WHERE id = ? AND enabled = 1 AND next_run_at = ?",
            [resumeAt, stamp, row.id, row.next_run_at],
          );
          continue;
        }
        const spec: HubBotRoutineScheduleSpec = {
          schedule_kind: normalizeScheduleKind(row.schedule_kind),
          interval_minutes: clampRoutineIntervalMinutes(row.interval_minutes),
          time_of_day: normalizeTimeOfDay(row.time_of_day) ?? HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY,
          days_of_week: parseStoredDays(row.days_of_week_json),
          timezone: normalizeTimeZone(row.timezone),
          quiet_hours_start: quietStart,
          quiet_hours_end: quietEnd,
        };
        const nextRunAt = computeNextRunAt(spec, stamp);
        const swapped = this.db.run(
          "UPDATE hubbot_routines SET next_run_at = ?, last_status = 'running', updated_at = ? WHERE id = ? AND enabled = 1 AND next_run_at = ?",
          [nextRunAt, stamp, row.id, row.next_run_at],
        );
        if (swapped.changes !== 1) continue;
        claimed.push({
          ...this.rowToPublic({ ...row, next_run_at: nextRunAt, last_status: "running", updated_at: stamp }, []),
          // Keyed on the PRE-claim slot: that is the occurrence being executed.
          claimed_slot_key: `schedule:${row.id}:${row.next_run_at}`,
        });
      }
      return claimed;
    }).immediate();
  }

  /**
   * Records one finished run, prunes history and updates the routine counters.
   * A repeated `slot_key` returns the stored run with `deduplicated: true` and
   * changes nothing (except draining any still-pending durable failure alert).
   * Keys are only remembered while their run row survives `HUBBOT_ROUTINE_KEEP_RUNS`.
   */
  recordRunResult(
    id: number,
    run: RecordRoutineRunInput,
  ): {
    routine: HubBotRoutinePublic;
    run: HubBotRoutineRunPublic;
    deduplicated?: true;
    briefing_retry_scheduled?: boolean;
    briefing_fallback_needed?: boolean;
    retry_scheduled?: boolean;
    retry_skipped_reason?: string;
    persistent_failure_alert_needed?: boolean;
    persistent_failure_alert_id?: number;
    persistent_failure_alert_dedup_key?: string;
  } {
    return this.db.transaction(() => this.writeRunResult(id, run)).immediate();
  }

  /**
   * Drains any durable `persistent_alert_pending = 1` rows from
   * `hubbot_routine_runs` using `enqueuePersistentFailureAlertInTx` inside a
   * single SQLite transaction (used on broker startup and recovery tests).
   */
  reconcilePendingPersistentAlerts(
    enqueueOverride?: EnqueuePersistentRoutineFailureAlertInTx,
  ): ReconcilePendingPersistentAlertsResult {
    const enqueue = enqueueOverride ?? this.enqueuePersistentFailureAlertInTx;
    if (!enqueue) {
      const pendingRow = this.db.query(
        "SELECT COUNT(*) AS cnt FROM hubbot_routine_runs WHERE persistent_alert_pending = 1",
      ).get() as { cnt: number } | null;
      return { drained: 0, remaining: Math.max(0, Number(pendingRow?.cnt ?? 0)), items: [] };
    }
    return this.db.transaction(() => {
      const rows = this.db.query(
        `SELECT
          r.id, r.routine_id, r.summary, r.finished_at, r.timed_out, r.partial_result,
          r.side_effect_state, r.side_effect_actions_json, r.retry_skipped_reason,
          r.persistent_alert_dedup_key, r.persistent_alert_consecutive_failures,
          rt.title AS routine_title, rt.report_room_id AS routine_report_room_id,
          rt.timezone AS routine_timezone, rt.consecutive_failures AS routine_consecutive_failures
         FROM hubbot_routine_runs r
         LEFT JOIN hubbot_routines rt ON rt.id = r.routine_id
         WHERE r.persistent_alert_pending = 1
         ORDER BY r.finished_at ASC, r.id ASC`,
      ).all() as Array<{
        id: number;
        routine_id: number;
        summary: string;
        finished_at: number;
        timed_out: number;
        partial_result: number;
        side_effect_state: string;
        side_effect_actions_json: string;
        retry_skipped_reason: string;
        persistent_alert_dedup_key: string;
        persistent_alert_consecutive_failures: number;
        routine_title: string | null;
        routine_report_room_id: string | null;
        routine_timezone: string | null;
        routine_consecutive_failures: number | null;
      }>;
      let drained = 0;
      let remaining = 0;
      const items: Array<{ run_id: number; routine_id: number; id: number; dedup_key: string }> = [];
      for (const row of rows) {
        if (!row.persistent_alert_dedup_key || row.routine_title === null) {
          this.db.run("UPDATE hubbot_routine_runs SET persistent_alert_pending = 0 WHERE id = ?", [row.id]);
          continue;
        }
        const sideEffectState = normalizeSideEffectState(row.side_effect_state);
        const alert: PersistentRoutineFailureAlert = {
          routine_id: row.routine_id,
          routine_title: row.routine_title,
          report_room_id: row.routine_report_room_id ?? "",
          timezone: normalizeTimeZone(row.routine_timezone),
          run_id: row.id,
          finished_at: Number(row.finished_at) || Date.now(),
          consecutive_failures: Math.max(
            Number(row.persistent_alert_consecutive_failures) || 0,
            Number(row.routine_consecutive_failures) || 0,
            1,
          ),
          retry_skipped_reason: row.retry_skipped_reason ?? "",
          dedup_key: row.persistent_alert_dedup_key,
          timed_out: Boolean(row.timed_out),
          partial_result: Boolean(row.partial_result),
          side_effect_state: sideEffectState,
          has_side_effects: sideEffectStateToHasSideEffects(sideEffectState),
          side_effect_actions: parseStoredActions(row.side_effect_actions_json ?? "[]"),
          summary: row.summary ?? "",
        };
        const result = this.tryDrainPersistentAlertInTx(row.id, alert, enqueue);
        if (result) {
          drained += 1;
          items.push({ run_id: row.id, routine_id: row.routine_id, id: result.id, dedup_key: result.dedup_key });
        } else {
          remaining += 1;
        }
      }
      return { drained, remaining, items };
    }).immediate();
  }

  private tryDrainPersistentAlertInTx(
    runId: number,
    alert: PersistentRoutineFailureAlert,
    enqueue: EnqueuePersistentRoutineFailureAlertInTx | undefined = this.enqueuePersistentFailureAlertInTx,
  ): PersistentRoutineFailureAlertResult | null {
    if (!enqueue) return null;
    try {
      const result = this.db.transaction(() => enqueue(this.db, alert))();
      if (result && Number.isFinite(Number(result.id)) && typeof result.dedup_key === "string" && result.dedup_key) {
        this.db.run("UPDATE hubbot_routine_runs SET persistent_alert_pending = 0 WHERE id = ?", [runId]);
        return { id: Number(result.id), dedup_key: result.dedup_key };
      }
      return null;
    } catch (error) {
      console.warn(
        `[hubbot] failed to enqueue persistent failure alert in TX for routine #${alert.routine_id} run #${runId}; keeping pending outbox:`,
        error instanceof Error ? error.message : String(error),
      );
      return null;
    }
  }

  /**
   * Resets `retry_count` and advances `next_run_at` to the normal schedule
   * after a daily briefing fallback post and ack have completed.
   */
  completeBriefingFallback(id: number, now: number = Date.now()): HubBotRoutinePublic {
    const numericId = Number(id);
    const stamp = Number.isFinite(now) ? Math.round(now) : Date.now();
    const row = this.getRow(numericId);
    if (!row) throw new HubBotRoutinesError(`루틴 #${id}을(를) 찾을 수 없습니다.`, 404, "not_found");
    const spec: HubBotRoutineScheduleSpec = {
      schedule_kind: normalizeScheduleKind(row.schedule_kind),
      interval_minutes: clampRoutineIntervalMinutes(row.interval_minutes),
      time_of_day: normalizeTimeOfDay(row.time_of_day) ?? HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY,
      days_of_week: parseStoredDays(row.days_of_week_json),
      timezone: normalizeTimeZone(row.timezone),
      quiet_hours_start: normalizeTimeOfDay(row.quiet_hours_start) ?? "",
      quiet_hours_end: normalizeTimeOfDay(row.quiet_hours_end) ?? "",
    };
    const nextRunAt = row.enabled ? computeNextRunAt(spec, stamp) : 0;
    this.db.run(
      "UPDATE hubbot_routines SET retry_count = 0, next_run_at = ?, updated_at = ? WHERE id = ?",
      [nextRunAt, stamp, numericId],
    );
    return this.getRoutine(numericId, true)!;
  }

  private writeRunResult(
    id: number,
    run: RecordRoutineRunInput,
  ): {
    routine: HubBotRoutinePublic;
    run: HubBotRoutineRunPublic;
    deduplicated?: true;
    briefing_retry_scheduled?: boolean;
    briefing_fallback_needed?: boolean;
    retry_scheduled?: boolean;
    retry_skipped_reason?: string;
    persistent_failure_alert_needed?: boolean;
    persistent_failure_alert_id?: number;
    persistent_failure_alert_dedup_key?: string;
  } {
    const numericId = Number(id);
    const row = this.getRow(numericId);
    if (!row) throw new HubBotRoutinesError(`루틴 #${id}을(를) 찾을 수 없습니다.`, 404, "not_found");
    const status: HubBotRoutineRunStatus = run.status === "ok" || run.status === "silent" ? run.status : "error";
    const trigger: HubBotRoutineTrigger = run.trigger === "manual" ? "manual" : "schedule";
    const now = Date.now();
    const startedAt = Number.isFinite(Number(run.started_at)) && Number(run.started_at) > 0
      ? Math.round(Number(run.started_at))
      : now;
    const finishedAt = Number.isFinite(Number(run.finished_at)) && Number(run.finished_at) > 0
      ? Math.round(Number(run.finished_at))
      : now;
    const summary = clipText(typeof run.summary === "string" ? run.summary : "", HUBBOT_ROUTINE_SUMMARY_MAX);
    const actions = Array.isArray(run.actions)
      ? run.actions.filter((entry): entry is string => typeof entry === "string").slice(0, 20)
      : [];
    const sideEffectActions = Array.isArray(run.side_effect_actions)
      ? run.side_effect_actions.filter((entry): entry is string => typeof entry === "string" && entry.trim().length > 0).slice(0, 20)
      : [];
    const explicitHasSideEffects = typeof run.has_side_effects === "boolean" ? run.has_side_effects : undefined;
    const sideEffectState: HubBotRoutineSideEffectState =
      explicitHasSideEffects === true || sideEffectActions.length > 0
        ? "present"
        : explicitHasSideEffects === false
          ? "none"
          : "unknown";
    const hasSideEffectsDbValue =
      sideEffectState === "present"
        ? 1
        : sideEffectState === "none"
          ? 0
          : (this.hasSideEffectsNullable ? null : 0);
    const timedOut = run.timed_out === true;
    const partialResult = run.partial_result === true;
    const receipt = normalizeRoutineUsageReceipt(run);
    const slotKey = typeof run.slot_key === "string" && run.slot_key.trim() ? run.slot_key.trim() : null;

    // Pre-compute deterministic retry and persistent-failure alert intent in memory
    // so both the run row and the alert intent persist in one INSERT inside this TX.
    const failures = status === "error" ? Number(row.consecutive_failures || 0) + 1 : 0;
    const currentRetry = Math.max(0, Number(row.retry_count) || 0);
    let nextRetry = currentRetry;
    let nextRunAt = Number(row.next_run_at) || 0;
    let briefingRetryScheduled = false;
    let briefingFallbackNeeded = false;
    let retryScheduled = false;
    let retrySkippedReason: string | undefined;
    let persistentFailureAlertNeeded = false;
    const normalizedTimeZone = normalizeTimeZone(row.timezone);
    if (trigger === "schedule" && Boolean(row.is_daily_briefing)) {
      if (status === "error") {
        if (currentRetry < HUBBOT_BRIEFING_MAX_RETRIES) {
          nextRetry = currentRetry + 1;
          nextRunAt = finishedAt + HUBBOT_BRIEFING_RETRY_DELAY_MS;
          briefingRetryScheduled = true;
        } else {
          // Retries exhausted: schedule another +15m retry window so if the
          // broker's raw fallback post fails, the routine does not stall until
          // tomorrow. Only `completeBriefingFallback` (after ok && message_id > 0)
          // resets `retry_count` and advances `next_run_at` to the normal schedule.
          nextRunAt = finishedAt + HUBBOT_BRIEFING_RETRY_DELAY_MS;
          briefingFallbackNeeded = true;
        }
      } else {
        nextRetry = 0;
      }
    } else if (!Boolean(row.is_daily_briefing)) {
      if (status === "ok" || status === "silent") {
        nextRetry = 0;
      } else if (trigger === "schedule") {
        const spec: HubBotRoutineScheduleSpec = {
          schedule_kind: normalizeScheduleKind(row.schedule_kind),
          interval_minutes: clampRoutineIntervalMinutes(row.interval_minutes),
          time_of_day: normalizeTimeOfDay(row.time_of_day) ?? HUBBOT_ROUTINE_DEFAULT_TIME_OF_DAY,
          days_of_week: parseStoredDays(row.days_of_week_json),
          timezone: normalizedTimeZone,
          quiet_hours_start: normalizeTimeOfDay(row.quiet_hours_start) ?? "",
          quiet_hours_end: normalizeTimeOfDay(row.quiet_hours_end) ?? "",
        };
        const computedNormalNext = row.enabled ? computeNextRunAt(spec, finishedAt) : 0;
        const normalNextRunAt = !row.enabled
          ? 0
          : (currentRetry === 0 && Number(row.next_run_at) > finishedAt
            ? Math.min(Number(row.next_run_at), computedNormalNext)
            : computedNormalNext);
        if (sideEffectState === "present") {
          // Fail-closed: never auto-retry a run that executed or attempted mutating tools.
          nextRetry = 0;
          nextRunAt = normalNextRunAt;
          retrySkippedReason = "side_effects_present";
          persistentFailureAlertNeeded = true;
        } else if (sideEffectState !== "none") {
          // Fail-closed whenever `side_effect_state` is not explicitly confirmed `"none"`
          // (e.g., broker HTTP timeout, crashing transport, or legacy sidecar even with `actions: []`).
          nextRetry = 0;
          nextRunAt = normalNextRunAt;
          retrySkippedReason = "unknown_side_effects";
          persistentFailureAlertNeeded = true;
        } else {
          const maxRetries = hubBotRoutineMaxRetries();
          if (!row.enabled) {
            nextRunAt = 0;
          } else if (currentRetry < maxRetries) {
            const delayMs = hubBotRoutineRetryBaseMs() * Math.pow(3, currentRetry);
            let candidateRetryAt = finishedAt + delayMs;
            if (
              spec.quiet_hours_start
              && spec.quiet_hours_end
              && spec.quiet_hours_start !== spec.quiet_hours_end
              && isInQuietHours(candidateRetryAt, spec.quiet_hours_start, spec.quiet_hours_end, spec.timezone)
            ) {
              candidateRetryAt = Math.max(
                nextQuietHoursEnd(candidateRetryAt, spec.quiet_hours_end, spec.timezone),
                candidateRetryAt,
              );
            }
            if (normalNextRunAt > 0 && candidateRetryAt < normalNextRunAt) {
              nextRetry = currentRetry + 1;
              nextRunAt = candidateRetryAt;
              retryScheduled = true;
            } else {
              nextRunAt = normalNextRunAt;
              retrySkippedReason = "normal_schedule_sooner";
              if (failures >= 2) {
                persistentFailureAlertNeeded = true;
              }
            }
          } else {
            // Bounded retries exhausted: stop at cap, keep normal schedule, alert operator.
            nextRetry = currentRetry;
            nextRunAt = normalNextRunAt;
            persistentFailureAlertNeeded = true;
          }
        }
      }
    }

    const persistentAlertDedupKey = persistentFailureAlertNeeded
      ? `routine:persistent_failure:${numericId}:${formatRoutineLocalDate(finishedAt, normalizedTimeZone)}`
      : "";
    const persistentAlertPendingInitial = persistentFailureAlertNeeded ? 1 : 0;
    const persistentAlertConsecutiveFailures = persistentFailureAlertNeeded ? failures : 0;

    const inserted = this.db.run(
      `INSERT OR IGNORE INTO hubbot_routine_runs (
        routine_id, trigger, status, notified, actions_json, summary, started_at, finished_at,
        input_tokens, output_tokens, total_tokens, tool_calls, duration_ms, provider, model, cost_usd, cost_status,
        slot_key, timed_out, partial_result, has_side_effects, side_effect_state, side_effect_actions_json,
        retry_skipped_reason, persistent_alert_dedup_key, persistent_alert_pending, persistent_alert_consecutive_failures
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [
        numericId,
        trigger,
        status,
        run.notified === true ? 1 : 0,
        JSON.stringify(actions),
        summary,
        startedAt,
        finishedAt,
        receipt.input_tokens,
        receipt.output_tokens,
        receipt.total_tokens,
        receipt.tool_calls,
        receipt.duration_ms,
        receipt.provider,
        receipt.model,
        receipt.cost_usd,
        receipt.cost_status,
        slotKey,
        timedOut ? 1 : 0,
        partialResult ? 1 : 0,
        hasSideEffectsDbValue,
        sideEffectState,
        JSON.stringify(sideEffectActions),
        retrySkippedReason ?? "",
        persistentAlertDedupKey,
        persistentAlertPendingInitial,
        persistentAlertConsecutiveFailures,
      ],
    );
    if (inserted.changes === 0 && slotKey) {
      const existing = this.db.query(
        `SELECT ${HUBBOT_ROUTINE_RUN_SELECT_COLUMNS}
         FROM hubbot_routine_runs WHERE routine_id = ? AND slot_key = ?`,
      ).get(numericId, slotKey) as HubBotRoutineRunRow | null;
      if (!existing) {
        throw new Error(`routine #${numericId}: run insert ignored but no run holds slot_key`);
      }
      let drainedAlert: PersistentRoutineFailureAlertResult | null = null;
      if (Number(existing.persistent_alert_pending) === 1 && existing.persistent_alert_dedup_key) {
        const existingSideEffectState = normalizeSideEffectState(existing.side_effect_state);
        drainedAlert = this.tryDrainPersistentAlertInTx(existing.id, {
          routine_id: numericId,
          routine_title: row.title,
          report_room_id: row.report_room_id ?? "",
          timezone: normalizedTimeZone,
          run_id: existing.id,
          finished_at: Number(existing.finished_at) || finishedAt,
          consecutive_failures: Math.max(
            Number(existing.persistent_alert_consecutive_failures) || 0,
            Number(row.consecutive_failures) || 0,
            1,
          ),
          retry_skipped_reason: existing.retry_skipped_reason ?? "",
          dedup_key: existing.persistent_alert_dedup_key,
          timed_out: Boolean(existing.timed_out),
          partial_result: Boolean(existing.partial_result),
          side_effect_state: existingSideEffectState,
          has_side_effects: sideEffectStateToHasSideEffects(existingSideEffectState),
          side_effect_actions: parseStoredActions(existing.side_effect_actions_json ?? "[]"),
          summary: existing.summary ?? "",
        });
      }
      return {
        routine: this.getRoutine(numericId, true)!,
        run: rowToRunPublic(existing),
        deduplicated: true,
        ...(existing.retry_skipped_reason ? { retry_skipped_reason: existing.retry_skipped_reason } : {}),
        ...(existing.persistent_alert_dedup_key
          ? {
            persistent_failure_alert_needed: true,
            persistent_failure_alert_dedup_key: existing.persistent_alert_dedup_key,
          }
          : {}),
        ...(drainedAlert ? { persistent_failure_alert_id: drainedAlert.id } : {}),
      };
    }

    const insertedRunId = Number(inserted.lastInsertRowid);
    this.db.run(
      `UPDATE hubbot_routines SET
        last_run_at = ?, last_status = ?, last_summary = ?, run_count = run_count + 1,
        consecutive_failures = ?, retry_count = ?, next_run_at = ?, updated_at = ?
       WHERE id = ?`,
      [finishedAt, status, summary, failures, nextRetry, nextRunAt, finishedAt, numericId],
    );

    let alertResult: PersistentRoutineFailureAlertResult | null = null;
    if (persistentFailureAlertNeeded) {
      alertResult = this.tryDrainPersistentAlertInTx(insertedRunId, {
        routine_id: numericId,
        routine_title: row.title,
        report_room_id: row.report_room_id ?? "",
        timezone: normalizedTimeZone,
        run_id: insertedRunId,
        finished_at: finishedAt,
        consecutive_failures: failures,
        retry_skipped_reason: retrySkippedReason ?? "",
        dedup_key: persistentAlertDedupKey,
        timed_out: timedOut,
        partial_result: partialResult,
        side_effect_state: sideEffectState,
        has_side_effects: sideEffectStateToHasSideEffects(sideEffectState),
        side_effect_actions: sideEffectActions,
        summary,
      });
    }

    // Read back before pruning, which may drop a run older than the kept window.
    const runRow = this.db.query(
      `SELECT ${HUBBOT_ROUTINE_RUN_SELECT_COLUMNS}
       FROM hubbot_routine_runs WHERE id = ?`,
    ).get(insertedRunId) as HubBotRoutineRunRow;
    // Keep the newest HUBBOT_ROUTINE_KEEP_RUNS rows per routine (never prune an undrained alert row).
    this.db.run(
      `DELETE FROM hubbot_routine_runs
       WHERE routine_id = ? AND persistent_alert_pending = 0 AND id NOT IN (
         SELECT id FROM hubbot_routine_runs WHERE routine_id = ?
         ORDER BY finished_at DESC, id DESC LIMIT ?
       )`,
      [numericId, numericId, HUBBOT_ROUTINE_KEEP_RUNS],
    );
    return {
      routine: this.getRoutine(numericId, true)!,
      run: rowToRunPublic(runRow),
      ...(briefingRetryScheduled ? { briefing_retry_scheduled: true } : {}),
      ...(briefingFallbackNeeded ? { briefing_fallback_needed: true } : {}),
      ...(retryScheduled ? { retry_scheduled: true } : {}),
      ...(retrySkippedReason ? { retry_skipped_reason: retrySkippedReason } : {}),
      ...(persistentFailureAlertNeeded ? { persistent_failure_alert_needed: true } : {}),
      ...(persistentFailureAlertNeeded ? { persistent_failure_alert_dedup_key: persistentAlertDedupKey } : {}),
      ...(alertResult ? { persistent_failure_alert_id: alertResult.id } : {}),
    };
  }
}
