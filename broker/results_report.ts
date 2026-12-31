// Results reports: how each area of the organization stands against its goal.
//
// Asked for results, a model lists what was done ("published 3 posts"), in prose
// that says nothing about the goal, with figures nobody can trace. Here the
// model hands over facts (`results`) and this module does the rest:
//
//   1. Every figure names the hub record it was read from, and the figure must
//      stand in that record. One that could not be read says why, and how it
//      will be; it never becomes 0 or a guess.
//   2. Code, not the model, compares: change since the last reading, distance to
//      the target, how long that takes at the present pace.
//   3. The page is written the same way each time: the conclusion, where each
//      area stands, what the person has to decide, then one part per area. Counts
//      of work done are kept at the end.
//
// Areas, goals and measures are data. Nothing here knows any of them by name.
// The report itself is stored as an ordinary HubBot report.

import type { Database } from "bun:sqlite";
import { RequestValidationError } from "./link_preview";

const DAY_MS = 24 * 60 * 60 * 1000;
const MAX_AREAS = 12;
const MAX_MEASURES = 6;
const MAX_NEXT = 5;
const MAX_DECISIONS = 6;
const MAX_SOURCES = 8;
/** Two readings closer than this say nothing about a pace. */
const PACE_MIN_DAYS = 3;
/** A window that rolls on (7 days, 28 days) can fall as easily as rise: only totals have a pace. */
const TOTALS: ReadonlySet<string> = new Set(["지금", "누적", "전체", "total"]);
/** Further out than this, a date is no forecast. */
const PACE_MAX_DAYS = 730;

type Reading = { value: number; source: string; at: string; dated: boolean; byPerson: boolean };

export type Measure = {
  name: string;
  unit: string;
  /** What the figure covers: total, 7 days, 28 days. Only like is compared with like. */
  window: string;
  better: "up" | "down";
  now: Reading | null;
  before: Reading | null;
  /** With no reading for today, the newest one that worked. It is shown with its date, never as today's. */
  last?: Reading | null;
  /** A target is confirmed when a person wrote it or approved it. */
  target: Reading | null;
  targetBy: string;
  missing: string;
  how: string;
};

export type Standing = "reached" | "closer" | "flat" | "away" | "first" | "unread" | "no_target";

export type Area = {
  name: string;
  goal: string;
  measures: Measure[];
  meaning: string;
  worked: string;
  failed: string;
  activity: string;
  next: { what: string; owner: string; due: string }[];
};

export type ResultsReport = {
  headline: string;
  period: string;
  areas: Area[];
  decisions: { question: string; recommend: string; by: string }[];
};

const STANDING_LABEL: Record<Standing, string> = {
  reached: "목표 달성",
  closer: "가까워지는 중",
  flat: "제자리",
  away: "멀어지는 중",
  first: "첫 측정",
  unread: "못 읽음",
  no_target: "목표치 없음",
};

/** A department of the hub, as `company.view()` tells it. Its goals and figures are the hub's own. */
type Bet = { title: string; bot: string; bot_id?: string; task_id?: number | null };
type Round = { no: number; started_at?: string; review_at: string; situation?: string; because?: string; bets: Bet[] };

export type Department = {
  id?: number;
  parent_id: number | null;
  name: string;
  goal: string;
  status: string;
  unit_kind?: string;
  measures: {
    id: number; name: string; kind: string; better: string; window: string; how: string; unit_label: string; reader: string;
    target: number | null; target_by: string; target_state: string;
    now: { value: number | null; at: string };
    before: { value: number | null; at: string } | null;
    readings: { value: number | null; note: string; read_at: string }[];
  }[];
  cycle: Round | null;
  /** Written down, but not begun. */
  draft?: Round | null;
  past: { learned: string }[];
};

/** How a department's measure is counted, in words. A running total stands by its pace, so by the week. */
const COUNTED: Record<string, string> = { now: "지금", total: "한 주 속도", day: "하루", "7d": "7일", "28d": "28일" };

const sameName = (one: string, other: string): boolean => one.replace(/\s+/g, "") === other.replace(/\s+/g, "");

const NO_MEASURE: Measure = {
  name: "결과 지표", unit: "", window: "", better: "up", now: null, before: null, target: null, targetBy: "",
  missing: "결과를 무엇으로 잴지 아직 정하지 않았습니다.", how: "부서의 결과 지표와 목표치를 먼저 정합니다.",
};

/** A day this near needs no year to be understood. */
function within11Months(iso: string): boolean {
  const away = Date.parse(iso) - Date.now();
  return away > -30 * 86_400_000 && away < 330 * 86_400_000;
}

function departmentMeasures(unit: Department): Measure[] {
  const results = unit.measures.filter((m) => m.kind === "result");
  if (!results.length) return [NO_MEASURE];
  return results.map((m) => {
    const read = (from: { value: number | null; at: string } | null | undefined): Reading | null =>
      from && from.value !== null ? { value: from.value, source: `measure:${m.id}`, at: from.at, dated: true, byPerson: false } : null;
    const last = m.readings.at(-1);
    // The newest try failed: what was read before it is no figure for today.
    const now = last && last.value === null ? null : read(m.now);
    const worked = m.readings.filter((row) => row.value !== null);
    const earlier = worked.at(-2);
    const newest = worked.at(-1);
    return {
      name: m.name,
      unit: m.unit_label,
      window: COUNTED[m.window] ?? m.window,
      better: m.better === "down" ? "down" : "up",
      now,
      last: now || !newest ? null : read({ value: newest.value, at: newest.read_at }),
      // A round's starting figure is no earlier reading while it is the only one.
      before: worked.length < 2 ? null : read(m.before) ?? (m.window === "total" || !earlier ? null : read({ value: earlier.value, at: earlier.read_at })),
      target: m.target === null || m.target_state === "declined" ? null : { value: m.target, source: `measure:${m.id}`, at: "", dated: false, byPerson: m.target_state === "confirmed" },
      targetBy: m.target_by.replace(/^(\d{4})-0?(\d+)-0?(\d+)$/, (iso, year, month, date) => `${within11Months(iso) ? "" : `${year}/`}${month}/${date}`),
      missing: last?.note.replace(/^못\s?읽음[\s:.,(]*/, "").replace(/[\s).]+$/, "") || (last ? "까닭이 적혀 있지 않습니다." : "아직 잰 적이 없습니다."),
      how: [m.reader, m.how].filter(Boolean).join(", ") || "잴 봇을 정해야 합니다.",
    };
  });
}

// --- Reading what the model handed over ------------------------------------

/**
 * `text` is what a figure may be read from. `said` is what a person said or
 * chose, which makes a target theirs. `dated` tells whether the time is when the
 * text was written, not when the row was last touched.
 */
type RecordRow = { text: string | null; said: string | null; at: string | null; dated: number; stale: number };

const RECORDS: Record<string, string> = {
  state: `SELECT topic || ' ' || summary || ' ' || next_action AS text, NULL AS said, updated_at AS at,
      revision = 1 AS dated, superseded_by IS NOT NULL AS stale
    FROM shared_states WHERE id = ? AND poison_flagged = 0`,
  // HubBot's own messages and the hub's notices only repeat figures from elsewhere.
  message: `SELECT m.text, CASE WHEN m.from_id = 'dashboard' OR LOWER(COALESCE(p.role, '')) = 'human' THEN m.text END AS said,
      m.sent_at AS at, 1 AS dated, 0 AS stale
    FROM messages m LEFT JOIN peers p ON p.id = m.from_id
    WHERE m.id = ? AND m.from_id <> 'hubbot' AND COALESCE(m.from_kind, '') <> 'system'`,
  task: `SELECT title || ' ' || description || ' ' || latest_update || ' ' || COALESCE((
        SELECT group_concat(json_extract(value, '$.text'), ' ') FROM json_each(CASE WHEN json_valid(updates_json) THEN updates_json ELSE '[]' END) WHERE type = 'object'
      ), '') AS text, NULL AS said, updated_at AS at, 0 AS dated, 0 AS stale
    FROM tasks WHERE id = ?`,
  schedule: "SELECT title || ' ' || why || ' ' || details AS text, NULL AS said, updated_at AS at, 0 AS dated, 0 AS stale FROM bot_schedules WHERE id = ?",
  // With options, only the one picked was approved, not every figure on the card.
  approval: `SELECT title || ' ' || summary || ' ' || COALESCE(selected_option, '') || ' ' || COALESCE(decision_note, '') || ' ' || COALESCE(answers_json, '') AS text,
      CASE WHEN status = 'approved' THEN
        COALESCE(selected_option, '') || ' ' || COALESCE(decision_note, '') || ' ' || COALESCE(answers_json, '')
        || CASE WHEN COALESCE(options_json, '[]') IN ('', '[]', 'null') THEN ' ' || title || ' ' || summary ELSE '' END
      END AS said, COALESCE(decided_at, created_at) AS at, 1 AS dated, 0 AS stale
    FROM human_approvals WHERE id = ?`,
};

function line(raw: unknown, max: number): string {
  return typeof raw === "string" ? raw.replace(/\s+/g, " ").trim().slice(0, max).trim() : "";
}

/** A sentence the person will read. One that is too long is sent back, not cut. */
function sentence(raw: unknown, max: number, where: string, errors: string[]): string {
  const full = line(raw, Number.MAX_SAFE_INTEGER).replace(/\s*[—–]\s*/g, ", ");
  if (full.length > max) errors.push(`${where}: ${max}자 안으로 줄이세요(지금 ${full.length}자).`);
  return full;
}

/** The same, and written as a sentence to the person, not as a note. */
function told(raw: unknown, max: number, where: string, errors: string[]): string {
  const full = sentence(raw, max, where, errors);
  if (/[가-힣]/.test(full) && !/(?:다|요|까)[.!?]?$/.test(full)) errors.push(`${where}: "…습니다"로 끝나는 문장으로 쓰세요. 메모처럼 끊지 말고 사내 약어도 풀어 쓰세요.`);
  return full;
}

/** "2027-01-04" as the rest of the page writes days: "1/4". */
function due(raw: unknown): string {
  return line(raw, 30).replace(/(?<!\d)\d{4}-0?(\d{1,2})-0?(\d{1,2})(?!\d)/g, "$1/$2");
}

/** At most `max` rows. More are sent back, not dropped. */
function rows(raw: unknown, max: number, where: string, errors: string[]): Record<string, unknown>[] {
  const all = list(raw);
  if (all.length > max) errors.push(`${where}: ${max}개까지입니다(지금 ${all.length}개).`);
  return all.slice(0, max);
}

function list(raw: unknown): Record<string, unknown>[] {
  return Array.isArray(raw) ? raw.filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === "object" && !Array.isArray(row)) : [];
}

function figure(raw: unknown): number | null {
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  if (typeof raw !== "string" || !raw.trim()) return null;
  const value = Number(raw.replace(/,/g, "").trim());
  return Number.isFinite(value) ? value : null;
}

/** Digits that are no figure: addresses, dates, times, versions, record numbers. */
const NOT_FIGURES = [
  /https?:\/\/\S+/g,
  /\d{4}[-./]\d{1,2}[-./]\d{1,2}(?:T[\d:.]+Z?)?/g,
  /(?<!\d)\d{1,2}월(?:\s*\d{1,2}일)?/g,
  // "12-24" is a day, "10-20%" and "10-20건" are figures.
  /(?<![\d-])(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?![\d%]|\s?(?:회|명|건|개|편|원|장|배|시간|분))/g,
  /\d{1,2}:\d{2}(?::\d{2})?/g,
  /[vV]?\d+(?:\.\d+){2,}/g,
  /#\s?\d+(?![\d,.]*\s?[백천만억%])/g,
];

/** Numbers that only name a day, a round or a length of time. In a sentence they claim nothing. */
const NAMES_A_TIME = [
  /(?<![\d/])(?:0?[1-9]|1[0-2])\/(?:0?[1-9]|[12]\d|3[01])(?![\d/%])/g,
  /(?<!\d)(?:19|20|21)\d{2}\s?년/g,
  /(?<!\d)(?:[1-9]|[12]\d|3[01])\s?일/g,
  /(?<!\d)(?:1?\d|2[0-4])\s?시(?!간|청)/g,
  /(?<!\d)\d{1,2}\s?(?:분기|주(?!문|소)|단계|회차|번째|차(?!례|이|량|액))/g,
  /(?<!\d)\d{1,3}\s?호(?![가-힣])/g,
];

const SMALL: Record<string, number> = { 십: 10, 백: 100, 천: 1000 };
const LARGE: Record<string, number> = { 만: 1e4, 억: 1e8, 조: 1e12 };

/** "2천5백만" is 25,000,000 and "1억 2천만" is 120,000,000. */
function koreanFigures(run: string): number[] {
  const values: number[] = [];
  let total = 0, section = 0, digits = 0, last = Infinity;
  for (const [part] of run.matchAll(/\d+(?:\.\d+)?|[십백천만억조]/g)) {
    if (part in SMALL) {
      section += digits * SMALL[part];
      digits = 0;
    } else if (part in LARGE) {
      // A scale that doesn't get smaller starts the next figure: "30만 40만".
      if (LARGE[part] >= last) {
        values.push(total);
        total = 0;
      }
      total += (section + digits) * LARGE[part];
      last = LARGE[part];
      section = digits = 0;
    } else digits = Number(part);
  }
  return [...values, total + section + digits];
}

/** The figures in a text, each as a number of its own: 1,300 holds no 30, and neither do 12-30 and #30. */
function figuresIn(text: string, leaveOut: RegExp[] = NOT_FIGURES): number[] {
  let plain = text.replace(/(\d),(?=\d{3}(?!\d))/g, "$1");
  for (const other of leaveOut) plain = plain.replace(other, " ");
  const found = plain.matchAll(/(?<![A-Za-z0-9_.])(?<![A-Za-z]-)([-−]?)(\d+(?:\.\d+)?(?![\d.]*\d)(?![A-Za-z]+\d)(?:[십백천만억조]+(?:\s?\d+(?:\.\d+)?(?=[십백천만억조]|\s?[원회명건개장]))?)*)/g);
  return [...found].flatMap(([, sign, run]) => koreanFigures(run).map((value) => (sign ? -value : value)));
}

const sameFigure = (one: number, other: number): boolean => Math.abs(one - other) <= Math.abs(other) * 1e-9;

export function saysFigure(text: string, value: number): boolean {
  return figuresIn(text).some((said) => sameFigure(said, value));
}

const REFERENCE = /^(state|message|task|schedule|approval):(\d+)$/;

function record(db: Database, source: string): RecordRow | null {
  const ref = REFERENCE.exec(source);
  return ref ? (db.query(RECORDS[ref[1]]).get(Number(ref[2])) as RecordRow | null) : null;
}

/** The text of the records a sentence leans on. */
function sourceText(db: Database, raw: unknown, where: string, errors: string[]): string {
  const texts: string[] = [];
  for (const entry of Array.isArray(raw) ? raw.slice(0, MAX_SOURCES) : []) {
    const source = line(entry, 60);
    const row = record(db, source);
    if (row) texts.push(row.text ?? "");
    else errors.push(`${where}(sources): ${source || "빈 값"}을(를) 읽을 수 없습니다. state:번호, message:번호처럼 적으세요.`);
  }
  return texts.join("\n");
}

/** Bots may have a digit in their name. It is no figure. */
function namesWithDigits(db: Database): RegExp[] {
  const rows = db.query("SELECT DISTINCT TRIM(alias) AS name FROM peers WHERE alias GLOB '*[^0-9 ]*' AND alias GLOB '*[0-9]*'").all() as { name: string }[];
  return rows.map(({ name }) => name).sort((one, other) => other.length - one.length)
    .map((name) => new RegExp(name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"));
}

/** Every figure in a sentence is one the report counted, or stands in a record it names. */
function backed(text: string, where: string, counted: number[], sources: string, errors: string[], leaveOut: RegExp[]): void {
  // "41% 줄었다" and "-41%" are the same claim.
  const known = [...counted, ...figuresIn(sources)].map(Math.abs);
  const loose = figuresIn(text, [...leaveOut, ...NOT_FIGURES, ...NAMES_A_TIME]).filter((value) => !known.some((one) => sameFigure(Math.abs(value), one)));
  if (loose.length) errors.push(`${where}: 숫자 ${[...new Set(loose)].join(", ")}의 근거가 없습니다. 그 숫자가 적힌 기록을 sources에 넣거나 숫자를 빼세요.`);
}

/** How many of something a next step will do. That is a plan, so no record can hold it yet. */
const PLANNED_COUNT = [/(?<![\d.,-])\d{1,2}\s?(?:개|편|가지|곳|장|번|안)(?!월)/g];

/** What may be said about a measure without naming a record. */
function countedFor(m: Measure): number[] {
  if (!m.now) return [m.last?.value, m.target?.value].filter((value): value is number => typeof value === "number");
  const change = m.before ? Math.abs(m.now.value - m.before.value) : null;
  const times = m.before?.value ? m.now.value / m.before.value : null;
  const full = share(m);
  return [
    m.now.value, m.before?.value, m.target?.value, change, daysToTarget(m),
    m.target ? Math.abs(m.target.value - m.now.value) : null,
    ...(times === null ? [] : [Math.round(times), Math.round(times * 10) / 10]),
    full === null ? null : Math.round(full),
    m.target && m.better === "down" && m.target.value > 0 ? Math.round((m.now.value / m.target.value) * 100) : null,
    standing(m) === "reached" ? 100 : null,
  ].filter((value): value is number => typeof value === "number");
}

function reading(db: Database, raw: unknown, sourceRaw: unknown, where: string, errors: string[], current = false): Reading | null {
  const value = figure(raw);
  if (value === null) {
    if (raw !== null && raw !== undefined && raw !== "") errors.push(`${where}: ${JSON.stringify(raw).slice(0, 40)}은(는) 숫자가 아닙니다. 단위 없이 숫자만 적으세요.`);
    return null;
  }
  const source = line(sourceRaw, 60);
  if (!REFERENCE.test(source)) {
    errors.push(`${where}: 값 ${value}의 출처가 없습니다. 읽은 기록을 state:번호, message:번호, task:번호, schedule:번호, approval:번호로 적으세요.`);
    return null;
  }
  const row = record(db, source);
  if (!row) {
    errors.push(`${where}: ${source}에서 읽을 수 없습니다. 값을 처음 적은 기록을 쓰세요.`);
    return null;
  }
  if (current && row.stale) {
    errors.push(`${where}: ${source}은(는) 새 기록으로 바뀐 옛 기록입니다. 가장 최근 기록에서 읽으세요.`);
    return null;
  }
  if (!saysFigure(row.text ?? "", value)) {
    errors.push(`${where}: ${source}에 ${value}이(가) 없습니다. 실제로 적힌 값을 쓰거나, 못 읽었으면 value를 비우고 missing에 까닭을 적으세요.`);
    return null;
  }
  return { value, source, at: row.at ?? "", dated: Boolean(row.dated), byPerson: saysFigure(row.said ?? "", value) };
}

function measure(db: Database, raw: Record<string, unknown>, where: string, errors: string[]): Measure {
  const name = line(raw.name, 40);
  const at = `${where} · ${name || "이름 없는 지표"}`;
  if (!name) errors.push(`${at}: 지표 이름이 필요합니다.`);
  const now = reading(db, raw.value, raw.source, at, errors, true);
  const window = line(raw.window, 20);
  if (now && !window) errors.push(`${at}: window에 무엇을 센 값인지(누적, 7일, 28일) 적으세요.`);
  const before = reading(db, raw.previous, raw.previous_source, `${at}(지난 값)`, errors);
  const missing = sentence(raw.missing, 160, `${at}(missing)`, errors);
  const how = sentence(raw.how, 160, `${at}(how)`, errors);
  if (figure(raw.value) === null && (!missing || !how)) {
    errors.push(`${at}: 값이 없으면 missing(못 읽은 까닭)과 how(누가 어떻게 잴지)를 모두 적으세요. 0이나 짐작으로 채우지 마세요.`);
  }
  return {
    name,
    unit: line(raw.unit, 12),
    window,
    better: raw.better === "down" ? "down" : "up",
    now,
    before,
    target: reading(db, raw.target, raw.target_source, `${at}(목표치)`, errors),
    targetBy: line(raw.target_by, 20),
    missing,
    how,
  };
}

const TASK_STATUS: Record<string, string> = { queued: "시작 전", in_progress: "진행 중으로 적힘", review: "확인 대기", done: "끝남" };

/** What the records say about one piece of work, so that nobody has to guess whether it moves. */
function workFacts(db: Database, bet: Bet, timeZone: string): string {
  const task = bet.task_id ? (db.query("SELECT status, latest_update AS said, updated_at AS at FROM tasks WHERE id = ?").get(bet.task_id) as { status: string; said: string; at: string } | null) : null;
  const bot = bet.bot_id ? (db.query("SELECT last_seen AS at FROM peers WHERE id = ?").get(bet.bot_id) as { at: string } | null) : null;
  const quiet = bot && Date.now() - Date.parse(bot.at) > 86_400_000 ? `${bet.bot}은(는) ${day(bot.at, timeZone)}부터 접속이 없음` : "";
  const work = task ? `task:${bet.task_id} ${TASK_STATUS[task.status] ?? task.status}, ${day(task.at, timeZone)} 갱신${task.said ? `, 마지막 글: ${line(task.said, 160)}` : ", 남긴 글 없음"}` : "";
  return `${bet.title}(${[bet.bot, work, quiet].filter(Boolean).join("; ")})`;
}

/** The hub looked into this when it planned the round, so it may be said without a further source. */
function roundText(unit: Department): string {
  const learned = unit.past.find((cycle) => cycle.learned)?.learned;
  return [unit.cycle, unit.draft].flatMap((round) => (round ? [round.situation, round.because] : [])).concat(learned).filter(Boolean).join("\n");
}

/** Where a department stands, for whoever writes about it: its figures, the round under way and what the last one taught. */
function departmentFacts(db: Database, unit: Department, timeZone: string): string {
  const round = unit.cycle ?? unit.draft;
  const learned = unit.past.find((cycle) => cycle.learned)?.learned;
  return [
    `- ${unit.name}${unit.goal ? `: ${unit.goal}` : ""}`,
    ...departmentMeasures(unit).map((m) => [measureLine(m), m.now ? [sinceText(m, timeZone), `${day(m.now.at, timeZone)} 기록`, m.targetBy && `${m.targetBy}까지`].filter(Boolean).join(", ") : `${unreadText(m, timeZone)} 잴 방법: ${m.how}`].join(". ")),
    round?.situation ? `조사한 상황${round.started_at ? `(${day(round.started_at, timeZone)}에 쓴 글)` : ""}: ${round.situation}` : "",
    round?.because ? `까닭: ${round.because}` : "",
    round ? `${unit.cycle ? `${round.no}회차 진행 중` : "계획만 있고 아직 시작하지 않음"}: ${round.bets.map((bet) => workFacts(db, bet, timeZone)).join(", ")}, 평가 ${day(round.review_at, timeZone)}` : "",
    learned ? `지난 회차에서 배운 것: ${learned}` : "",
  ].filter(Boolean).join(" | ");
}

/** Check and read `results`. Every problem is told at once, so one retry is enough. */
export function readResults(db: Database, raw: unknown, timeZone: string, departments: Department[] = []): ResultsReport {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new RequestValidationError("results must be an object");
  const body = raw as Record<string, unknown>;
  const errors: string[] = [];
  const names = namesWithDigits(db);
  const headline = told(body.headline, 90, "headline", errors);
  if (!headline) errors.push("headline: 결론 한 문장이 필요합니다.");
  // "Every area is at 0 to 36%" hides the one that has reached its target.
  if (/\d\s*%?\s*[~∼～–-]\s*\d+(?:\.\d+)?\s*%/.test(headline)) errors.push("headline: 서로 다른 지표를 한 범위로 묶지 마세요. 목표에 닿은 곳과 멀리 있는 곳을 나눠 말합니다.");
  // A unit that only groups bots has no result of its own to report on.
  const units = departments.filter((unit) => unit.parent_id !== null && unit.status === "active" && (unit.unit_kind !== "org" || unit.measures.some((m) => m.kind === "result")));
  const sources: string[] = [];
  const seen = new Set<string>();
  const areas = rows(body.areas, MAX_AREAS, "areas", errors).map((row, index): Area => {
    const name = line(row.name, 40);
    const where = name || `분야 ${index + 1}`;
    if (!name) errors.push(`${where}: 이름이 필요합니다.`);
    const unit = units.find((entry) => sameName(entry.name, name));
    if (unit && seen.has(unit.name)) errors.push(`${where}: 같은 부서가 두 번 있습니다. 하나로 합치세요.`);
    if (unit) seen.add(unit.name);
    if (units.length && !unit) errors.push(`${where}: 회사에 없는 부서입니다. 부서 이름을 그대로 쓰고, 부서 밖의 일은 그 일이 닿는 부서의 activity에 적으세요.`);
    const measures = unit ? departmentMeasures(unit) : rows(row.measures, MAX_MEASURES, `${where}(measures)`, errors).map((entry) => measure(db, entry, where, errors));
    if (!measures.length) errors.push(`${where}: 결과 지표가 하나는 필요합니다. 발행 수 같은 활동 수는 activity에 적으세요.`);
    const next = rows(row.next, MAX_NEXT, `${where}(next)`, errors).map((step) => ({ what: sentence(step.what, 200, `${where}(next)`, errors), owner: line(step.owner, 40), due: due(step.due) })).filter((step) => step.what);
    if (!next.length) errors.push(`${where}: 다음 수(next)가 하나는 필요합니다.`);
    for (const step of next) if (!step.owner || !step.due) errors.push(`${where}: 다음 수 "${step.what.slice(0, 30)}"에 담당(owner)과 날짜(due)가 필요합니다.`);
    const said = {
      meaning: told(row.meaning, 120, `${where}(meaning)`, errors),
      worked: told(row.worked, 120, `${where}(worked)`, errors),
      failed: told(row.failed, 120, `${where}(failed)`, errors),
      activity: told(row.activity, 120, `${where}(activity)`, errors),
    };
    const records = [unit ? roundText(unit) : "", sourceText(db, row.sources, where, errors)].join("\n");
    sources.push(records);
    const counted = [...measures.flatMap(countedFor), ...(unit?.measures ?? []).flatMap((m) => (m.now.value === null ? [] : [m.now.value]))];
    const goal = unit?.goal || sentence(row.goal, 200, `${where}(goal)`, errors);
    if (!unit?.goal) backed(goal, `${where}(goal)`, counted, records, errors, names);
    for (const [part, text] of Object.entries(said)) backed(text, `${where}(${part})`, counted, records, errors, names);
    for (const step of next) backed(step.what, `${where}(next)`, counted, records, errors, [...names, ...PLANNED_COUNT]);
    return { name: unit?.name ?? name, goal, measures, ...said, next };
  });
  if (!areas.length) errors.push("areas: 분야가 하나는 필요합니다.");
  // A figure with nothing to hold it against says what was done, not how far it got.
  const read = areas.flatMap((area) => area.measures).filter((m) => m.now);
  if (!units.length && read.filter((m) => !m.target && !m.before).length * 2 > read.length) {
    errors.push("measures: 목표치도 지난 값도 없는 지표가 절반을 넘습니다. 그러면 한 일의 목록일 뿐입니다. list_shared_states로 목표치와 지난 값을 찾아 넣고, 활동 수는 activity로 옮기세요.");
  }
  // Counting departments ("two of eight moved") needs no record.
  const counted = [0, ...areas.map((_, at) => at + 1), ...areas.flatMap((area) => area.measures.flatMap(countedFor))];
  backed(headline, "headline", counted, sources.join("\n"), errors, names);
  const decisions = rows(body.decisions, MAX_DECISIONS, "decisions", errors).map((row) => {
    const question = sentence(row.question, 120, "decisions(question)", errors);
    if (question && !question.endsWith("?")) errors.push(`decisions: "${question.slice(0, 30)}"을(를) 예나 아니요로 답할 수 있는 질문으로 쓰세요.`);
    const recommend = sentence(row.recommend, 160, "decisions(recommend)", errors).replace(/^추천\s*[:：]\s*/, "");
    backed(`${question} ${recommend}`, "decisions", counted, sourceText(db, row.sources, "decisions", errors), errors, names);
    return { question, recommend, by: due(row.by) };
  }).filter((row) => row.question);
  const left = body.only_some === true && areas.length ? [] : units.filter((unit) => !areas.some((area) => sameName(area.name, unit.name)));
  if (left.length) {
    // The first call comes empty to ask how the departments stand; nothing else is wrong with it.
    if (!areas.length) errors.length = 0;
    errors.unshift(`areas: 빠진 부서가 있습니다: ${left.map((unit) => unit.name).join(", ")}. 사용자가 일부만 물었을 때만 only_some을 true로 둡니다. 부서마다 지금 이렇습니다.\n${left.map((unit) => departmentFacts(db, unit, timeZone)).join("\n")}\n여기 적힌 상황과 진행만 사실로 쓰세요. 더 필요한 것은 조회해서 확인하고, 시작했는지 모르는 일을 "진행 중"이라고 쓰거나, 어느 부서 일인지 기록에 없는 일을 그 부서의 성과로 쓰지 마세요. 글 속의 "오늘"은 그 글을 쓴 날이고, 마감이나 예정일은 끝낸 날이 아닙니다.`);
  }
  if (errors.length) throw new RequestValidationError(`results를 고쳐 다시 부르세요.\n- ${errors.slice(0, 20).join("\n- ")}`);
  return { headline, period: line(body.period, 60), areas, decisions };
}

// --- What the figures say ---------------------------------------------------

/** Progress in the wanted direction since the reading before. */
function gain(m: Measure): number | null {
  if (!m.now || !m.before) return null;
  const change = m.now.value - m.before.value;
  return m.better === "down" ? -change : change;
}

export function standing(m: Measure): Standing {
  if (!m.now) return "unread";
  if (m.target !== null && (m.better === "down" ? m.now.value <= m.target.value : m.now.value >= m.target.value)) return "reached";
  const moved = gain(m);
  if (m.target === null) return "no_target";
  if (moved === null) return "first";
  return moved > 0 ? "closer" : moved < 0 ? "away" : "flat";
}

/** Days to the target at the pace between the two readings, or null when they say nothing about it. */
export function daysToTarget(m: Measure): number | null {
  const moved = gain(m);
  if (!TOTALS.has(m.window.toLowerCase()) || !m.now?.dated || !m.before?.dated || m.target === null || !moved || moved <= 0 || standing(m) !== "closer") return null;
  const apart = (Date.parse(m.now.at) - Date.parse(m.before.at)) / DAY_MS;
  if (!(apart >= PACE_MIN_DAYS)) return null;
  const days = Math.ceil(Math.abs(m.target.value - m.now.value) / (moved / apart));
  return days <= PACE_MAX_DAYS ? days : null;
}

function num(value: number): string {
  return value.toLocaleString("ko-KR", Math.abs(value) < 1 ? { maximumSignificantDigits: 2 } : { maximumFractionDigits: 2 });
}

function withUnit(value: number, m: Measure): string {
  return `${num(value)}${m.unit}`;
}

function measureName(m: Measure): string {
  // "28일 조회" says by itself what it covers.
  const saysSo = /\d+\s?일|(?:하루|한 ?주|한 ?달|주간|월간)/.test(m.name);
  return m.window && m.window !== COUNTED.now && !saysSo ? `${m.name}(${m.window})` : m.name;
}

function day(iso: string, timeZone: string): string {
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return "";
  return new Intl.DateTimeFormat("ko-KR", { timeZone, month: "numeric", day: "numeric" }).format(at).replace(/\.\s*/g, "/").replace(/\/$/, "");
}

function changeText(m: Measure): string {
  if (!m.now || !m.before) return "";
  const change = m.now.value - m.before.value;
  if (!change) return "변화 없음";
  return `${change > 0 ? "+" : "-"}${num(Math.abs(change))}${m.unit}`;
}

/** A target nobody confirmed says so wherever it is shown. */
function targetFigure(m: Measure, target: Reading): string {
  return `${withUnit(target.value, m)}${target.byPerson ? "" : "(제안)"}`;
}

function targetText(m: Measure): string {
  if (m.target === null) return "";
  return `목표 ${targetFigure(m, m.target)}${m.targetBy ? `, ${m.targetBy}까지` : ""}`;
}

/** "12/24 26명에서 +4명", with no day when both figures come from one record. */
function sinceText(m: Measure, timeZone: string): string {
  if (!m.now || !m.before) return "";
  const from = m.before.at === m.now.at ? "지난 값" : day(m.before.at, timeZone);
  return `${from} ${withUnit(m.before.value, m)}에서 ${changeText(m)}`;
}

/** Why there is no figure for today, and the newest one there was. */
function unreadText(m: Measure, timeZone: string): string {
  return m.last ? `${m.missing.replace(/[.\s]*$/, ".")} 마지막으로 읽은 값은 ${day(m.last.at, timeZone)} ${withUnit(m.last.value, m)}입니다.` : m.missing;
}

/** How full the bar is. Only a target worth growing toward has one. */
function share(m: Measure): number | null {
  if (!m.now || m.target === null || m.better === "down" || m.target.value <= 0) return null;
  return Math.max(0, Math.min(100, (m.now.value / m.target.value) * 100));
}

/** The first measure that could be read stands for the area; with none, the first. */
function leading(area: Area): Measure {
  return area.measures.find((m) => m.now) ?? area.measures[0];
}

function areaLine(area: Area): string {
  return measureLine(leading(area));
}

function measureLine(m: Measure): string {
  if (!m.now) return `${measureName(m)} 못 읽음`;
  const change = changeText(m);
  const full = share(m);
  const target = m.target === null ? "목표치 없음" : `목표 ${targetFigure(m, m.target)}${full === null ? "" : `의 ${Math.round(full)}%`}`;
  return `${measureName(m)} ${withUnit(m.now.value, m)}${change ? ` (${change})` : ""}, ${target}`;
}

// --- The page ---------------------------------------------------------------

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
function esc(text: string): string {
  return text.replace(/[&<>"']/g, (ch) => ESCAPES[ch]);
}

/** The page stands on its own: no font, script or picture is fetched. */
const PAGE_CSS = [
  ":root{--bg:#fcfbf8;--ink:#1a1a17;--ink2:#5d5c55;--line:#dcd9d0;--deep:#1f3a2e;--on:#fcfbf8;--on2:rgba(252,251,248,.76);--mark:#1f3a2e;--over:#9a3b1e;",
  "--serif:'Noto Serif KR','Nanum Myeongjo','AppleMyungjo','Batang',Georgia,serif}",
  "@media(prefers-color-scheme:dark){:root{--bg:#141613;--ink:#ecebe4;--ink2:#a9a89f;--line:#343730;--mark:#9cc3ae;--over:#e59676}}",
  "body{background:var(--bg);color:var(--ink);overflow-x:clip}",
  ".rr{max-width:1080px;padding:24px 20px 0;word-break:keep-all;overflow-wrap:anywhere;font-size:15px;line-height:1.6}",
  ".rr h1,.rr h2,.rr .v,.rr .n{font-family:var(--serif);font-weight:600;letter-spacing:-.02em}",
  ".rr header{display:block;margin:0}",
  ".rr .kick{font-size:13px;color:var(--ink2);border-bottom:1px solid var(--ink);padding-bottom:10px;margin:0 0 22px}",
  ".rr h1{font-size:clamp(27px,5.4vw,50px);line-height:1.24;margin:0;max-width:17em}",
  ".rr .facts{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin:28px 0 0;padding:0;list-style:none}",
  ".rr .facts li{border-top:1px solid var(--ink);padding-top:8px;font-size:13px;color:var(--ink2)}",
  ".rr .n{display:block;font-size:34px;line-height:1.15;color:var(--ink)}",
  ".rr .areas{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:36px 32px;margin:44px 0 0}",
  ".rr .area{border-top:1px solid var(--ink);padding-top:12px;position:relative}",
  ".rr .area::before{content:'';position:absolute;top:-1px;left:0;width:56px;height:4px;background:var(--mark)}",
  ".rr .area h2{font-size:20px;margin:0}",
  ".rr .top{display:flex;justify-content:space-between;align-items:baseline;gap:4px 12px;flex-wrap:wrap}",
  ".rr .tag{font-size:13px;font-weight:600;color:var(--ink2);white-space:nowrap}.rr .tag.good{color:var(--mark)}.rr .tag.bad{color:var(--over)}",
  ".rr .m{margin:14px 0 0}.rr .m .v{font-size:30px;line-height:1.2}.rr .m .v.none{color:var(--ink2);font-size:22px}",
  ".rr .k,.rr .d{font-size:13px;color:var(--ink2)}",
  ".rr .bar{height:10px;background:var(--line);margin:6px 0 5px;position:relative}",
  ".rr .bar i{position:absolute;inset:0 auto 0 0;background:var(--mark)}.rr .bar.over i{background:var(--over)}",
  ".rr .bar b{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink)}",
  ".rr .goal{margin:2px 0 0}.rr .mean{margin:14px 0 0}",
  ".rr dl{margin:10px 0 0;display:grid;grid-template-columns:3em 1fr;gap:4px 10px;font-size:14px}",
  ".rr dt{color:var(--ink2);font-weight:600;white-space:nowrap}.rr dd{margin:0}.rr dd .d{white-space:nowrap}",
  ".rr details{border-top:1px solid var(--line);margin-top:12px;font-size:14px}",
  ".rr summary{cursor:pointer;color:var(--ink2);padding:8px 0;font-size:13px}.rr summary:focus-visible{outline:2px solid var(--mark);outline-offset:3px}",
  ".rr details dl{grid-template-columns:5em 1fr;margin:0 0 8px}",
  ".rr .ask{background:var(--deep);color:var(--on);box-shadow:0 0 0 100vmax var(--deep);clip-path:inset(0 -100vmax);padding:32px 0;margin:52px 0 0}",
  ".rr .ask h2{font-size:24px;margin:0 0 6px}.rr .ask ol{list-style:none;margin:0;padding:0}",
  ".rr .ask li{padding:14px 0;border-bottom:1px solid rgba(252,251,248,.24)}.rr .ask li:last-child{border-bottom:0}",
  ".rr .ask b{font-size:17px}.rr .ask div,.rr .ask span{color:var(--on2)}",
  ".rr .more{margin-top:44px}.rr .more ul{margin:0 0 12px;padding-left:18px;color:var(--ink2)}",
  ".rr footer{margin:24px 0;color:var(--ink2);font-size:13px}",
  "@media print{.rr .area{break-inside:avoid}}",
].join("");

const GOOD: ReadonlySet<Standing> = new Set(["reached", "closer"]);

function tag(s: Standing): string {
  return `<span class="tag${GOOD.has(s) ? " good" : s === "away" ? " bad" : ""}">${STANDING_LABEL[s]}</span>`;
}

/** The figure against its target. The line marks the target; a limit that is passed shows by how much. */
function barHtml(m: Measure): string {
  if (!m.now || !m.target) return "";
  const [now, target] = [Math.max(0, m.now.value), Math.max(0, m.target.value)];
  const whole = Math.max(now, target);
  if (!whole) return "";
  const at = (value: number): string => ((value / whole) * 100).toFixed(1);
  const over = m.better === "down" && now > target;
  return `<div class="bar${over ? " over" : ""}" role="img" aria-label="${esc(`${withUnit(m.now.value, m)}, 목표 ${withUnit(m.target.value, m)}`)}"><i style="width:${at(now)}%"></i><b style="left:min(${at(target)}%,calc(100% - 2px))"></b></div>`;
}

/** What is still missing to the target, in the measure's own unit. */
function leftText(m: Measure): string {
  if (!m.now || !m.target) return "";
  const gap = Math.abs(m.target.value - m.now.value);
  if (standing(m) !== "reached") return `${withUnit(gap, m)} ${m.better === "down" ? "더 줄이기" : "남음"}`;
  return gap ? `${withUnit(gap, m)} ${m.better === "down" ? "여유" : "더 넘김"}` : "";
}

function measureHtml(m: Measure, timeZone: string, alone: boolean): string {
  const name = `<span class="k">${esc(measureName(m))}${m.now ? `, ${day(m.now.at, timeZone)}` : ""}</span>`;
  // With one measure the tag stands next to the name of the area.
  const mark = alone ? "" : tag(standing(m));
  if (!m.now) {
    return `<div class="m"><div class="top">${name}${mark}</div><div class="v none">못 읽음</div><div class="d">${esc(unreadText(m, timeZone))}</div><div class="d">잴 방법: ${esc(m.how)}</div></div>`;
  }
  const full = share(m);
  const days = daysToTarget(m);
  const facts = [
    full === null ? "" : `${Math.round(full)}%`,
    leftText(m),
    m.target ? targetText(m) : "목표치 없음",
    sinceText(m, timeZone),
    days === null ? "" : `지금 속도면 약 ${num(days)}일 뒤 목표`,
  ].filter(Boolean).join(" · ");
  return `<div class="m"><div class="top">${name}${mark}</div><div class="v">${esc(withUnit(m.now.value, m))}</div>${barHtml(m)}<div class="d">${esc(facts)}</div></div>`;
}

function rowsHtml(entries: (readonly [string, string])[]): string {
  const said = entries.filter(([, html]) => html);
  return said.length ? `<dl>${said.map(([label, html]) => `<dt>${label}</dt><dd>${html}</dd>`).join("")}</dl>` : "";
}

function areaHtml(area: Area, timeZone: string): string {
  const alone = area.measures.length === 1;
  const more = rowsHtml([["통한 것", esc(area.worked)], ["한 일", esc(area.activity)]]);
  return [
    `<section class="area"><div class="top"><h2>${esc(area.name)}</h2>${alone ? tag(standing(area.measures[0])) : ""}</div>`,
    `<p class="d goal">${area.goal ? esc(area.goal) : "정해진 목표가 없습니다."}</p>`,
    ...area.measures.map((m) => measureHtml(m, timeZone, alone)),
    area.meaning ? `<p class="mean">${esc(area.meaning)}</p>` : "",
    rowsHtml([
      ...area.next.map((step, at) => [at ? "" : "다음", `${esc(step.what)} <span class="d">${esc(`${step.owner}, ${step.due}`)}</span>`] as const),
      ["문제", esc(area.failed)],
    ]),
    more ? `<details><summary>더 보기</summary>${more}</details>` : "",
    "</section>",
  ].join("");
}

const RECORD_LABEL: Record<string, string> = { state: "기록", message: "메시지", task: "업무", schedule: "일정", approval: "결정", measure: "지표" };

/** "state:12" as a person reads it: "기록 #12". */
function sourceLabel(source: string): string {
  const [kind, id] = source.split(":");
  return `${RECORD_LABEL[kind]} #${id}`;
}

function sourcesOf(report: ResultsReport): string[] {
  return report.areas.flatMap((area) => area.measures.filter((m) => m.now).map((m) =>
    `${area.name} ${measureName(m)}: ${[m.before, m.now].flatMap((read) => (read ? [sourceLabel(read.source)] : [])).filter((label, at, all) => all.indexOf(label) === at).join(" → ")}${m.target && m.target.source !== m.now?.source ? `, 목표 ${sourceLabel(m.target.source)}` : ""}`));
}

export function resultsHtml(report: ResultsReport, title: string, timeZone: string): string {
  const stands = report.areas.flatMap((area) => area.measures).map(standing);
  const reached = stands.filter((one) => one === "reached").length;
  const blind = stands.filter((one) => one === "unread" || one === "no_target").length;
  return [
    `<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>${esc(title)}</title><style>${PAGE_CSS}</style></head><body><div class="wrap rr">`,
    `<header><p class="kick">${esc([title, report.period].filter(Boolean).join(" · "))}</p><h1>${esc(report.headline)}</h1></header>`,
    `<ul class="facts">${[[reached, "목표에 닿은 지표"], [stands.length - reached - blind, "아직 남은 지표"], [blind, "값이나 목표가 빈 지표"]].map(([count, label]) => `<li><span class="n">${count}</span>${label}</li>`).join("")}</ul>`,
    `<div class="areas">${report.areas.map((area) => areaHtml(area, timeZone)).join("")}</div>`,
    report.decisions.length
      ? `<section class="ask"><h2>정하실 일 ${report.decisions.length}건</h2><ol>${report.decisions.map((row) => `<li><b>${esc(row.question)}</b>${row.by ? ` <span>${esc(row.by)}까지</span>` : ""}${row.recommend ? `<div>추천: ${esc(row.recommend)}</div>` : ""}</li>`).join("")}</ol></section>`
      : "",
    `<details class="more"><summary>숫자의 출처</summary><ul>${sourcesOf(report).map((row) => `<li>${esc(row)}</li>`).join("")}</ul></details>`,
    `<footer>숫자는 허브 기록에서 읽었고, 변화와 목표까지의 거리는 허브가 셌습니다. 날짜는 기록한 날입니다.</footer>`,
    "</div></body></html>",
  ].join("");
}

/** The same report as text, for the phone app's own viewer and for search. */
export function resultsMarkdown(report: ResultsReport, timeZone: string): string {
  const out: string[] = [`**${report.headline}**`, ""];
  if (report.period) out.push(report.period, "");
  out.push("## 지금 어디인가", "");
  for (const area of report.areas) out.push(`- **${area.name}** ${STANDING_LABEL[standing(leading(area))]}: ${areaLine(area)}`);
  if (report.decisions.length) {
    out.push("", `## 정하실 일 ${report.decisions.length}건`, "");
    report.decisions.forEach((row, at) => out.push(`${at + 1}. **${row.question}**${row.by ? ` (${row.by}까지)` : ""}${row.recommend ? ` 추천: ${row.recommend}` : ""}`));
  }
  for (const area of report.areas) {
    out.push("", `## ${area.name}`, "", area.goal ? `목표: ${area.goal}` : "정해진 목표가 없습니다.", "");
    for (const m of area.measures) {
      if (!m.now) {
        out.push(`- **${measureName(m)}** 못 읽음: ${unreadText(m, timeZone)} 잴 방법: ${m.how}`);
        continue;
      }
      const days = daysToTarget(m);
      const since = sinceText(m, timeZone);
      out.push(`- **${measureName(m)} ${withUnit(m.now.value, m)}** ${[`${STANDING_LABEL[standing(m)]}.`, [targetText(m), since].filter(Boolean).join(", ")].filter(Boolean).join(" ")}${days === null ? "" : `, 지금 속도면 약 ${num(days)}일 뒤 목표`}`);
    }
    out.push("");
    for (const [label, text] of [["뜻", area.meaning], ["통한 것", area.worked], ["문제", area.failed]]) if (text) out.push(`- **${label}:** ${text}`);
    for (const step of area.next) out.push(`- **다음 수:** ${step.what} (${step.owner}, ${step.due})`);
  }
  const activity = report.areas.filter((area) => area.activity);
  if (activity.length) out.push("", "## 그동안 한 일", "", ...activity.map((area) => `- **${area.name}** ${area.activity}`));
  out.push("", "## 숫자의 출처", "", ...sourcesOf(report).map((row) => `- ${row}`));
  return out.join("\n");
}

/** What goes into the chat above the report's card. */
export function resultsChatText(report: ResultsReport): string {
  return [
    report.headline,
    "",
    ...report.areas.map((area) => `- **${area.name}** ${STANDING_LABEL[standing(leading(area))]}: ${areaLine(area)}`),
    ...(report.decisions.length ? ["", `정하실 일이 ${report.decisions.length}건 있습니다. 첫째: ${report.decisions[0].question}`] : []),
  ].join("\n");
}

/** Turn `results` into the fields of an ordinary report. */
export function buildResultsReport(db: Database, raw: unknown, titleRaw: unknown, timeZone: string, departments: Department[] = []): Record<string, unknown> {
  const report = readResults(db, raw, timeZone, departments);
  const title = line(titleRaw, 120) || "성과 보고";
  return {
    title,
    summary: report.headline,
    category: "analysis",
    format: "html",
    body_html: resultsHtml(report, title, timeZone),
    body_md: resultsMarkdown(report, timeZone),
    sections: [{ kind: "results", ...report }],
  };
}
