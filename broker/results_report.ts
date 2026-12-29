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
/** Two readings closer than this say nothing about a pace. */
const PACE_MIN_DAYS = 3;
/** A window that rolls on (7 days, 28 days) can fall as easily as rise: only totals have a pace. */
const TOTALS: ReadonlySet<string> = new Set(["", "누적", "전체", "total"]);
/** Further out than this, a date is no forecast. */
const PACE_MAX_DAYS = 730;

type Reading = { value: number; source: string; at: string; byPerson: boolean };

export type Measure = {
  name: string;
  unit: string;
  /** What the figure covers: total, 7 days, 28 days. Only like is compared with like. */
  window: string;
  better: "up" | "down";
  now: Reading | null;
  before: Reading | null;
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

// --- Reading what the model handed over ------------------------------------

const RECORDS: Record<string, string> = {
  state: "SELECT topic || ' ' || summary || ' ' || next_action AS text, updated_at AS at, 0 AS person FROM shared_states WHERE id = ?",
  message: "SELECT m.text, m.sent_at AS at, p.role = 'human' AS person FROM messages m LEFT JOIN peers p ON p.id = m.from_id WHERE m.id = ?",
  task: "SELECT title || ' ' || description || ' ' || latest_update || ' ' || updates_json AS text, updated_at AS at, 0 AS person FROM tasks WHERE id = ?",
  schedule: "SELECT title || ' ' || why || ' ' || details AS text, updated_at AS at, 0 AS person FROM bot_schedules WHERE id = ?",
  approval: "SELECT title || ' ' || summary || ' ' || COALESCE(selected_option, '') || ' ' || COALESCE(decision_note, '') AS text, COALESCE(decided_at, created_at) AS at, status = 'approved' AS person FROM human_approvals WHERE id = ?",
};

function line(raw: unknown, max: number): string {
  return typeof raw === "string" ? raw.replace(/\s+/g, " ").trim().slice(0, max).trim() : "";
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

/** Whether a figure stands in a text as a number of its own: 30 is not in 1,300. */
export function saysFigure(text: string, value: number): boolean {
  const found = text.replace(/(\d),(?=\d{3}(?!\d))/g, "$1").match(/\d+(?:\.\d+)?/g) ?? [];
  return found.some((token) => Number(token) === Math.abs(value));
}

function reading(db: Database, raw: unknown, sourceRaw: unknown, where: string, errors: string[]): Reading | null {
  const value = figure(raw);
  if (value === null) return null;
  const source = line(sourceRaw, 60);
  const ref = /^(state|message|task|schedule|approval):(\d+)$/.exec(source);
  if (!ref) {
    errors.push(`${where}: 값 ${value}의 출처가 없습니다. 읽은 기록을 state:번호, message:번호, task:번호, schedule:번호, approval:번호로 적으세요.`);
    return null;
  }
  const row = db.query(RECORDS[ref[1]]).get(Number(ref[2])) as { text: string | null; at: string | null; person: number | null } | null;
  if (!row) {
    errors.push(`${where}: ${source} 기록이 없습니다.`);
    return null;
  }
  if (!saysFigure(row.text ?? "", value)) {
    errors.push(`${where}: ${source}에 ${value}이(가) 없습니다. 실제로 적힌 값을 쓰거나, 못 읽었으면 value를 비우고 missing에 까닭을 적으세요.`);
    return null;
  }
  return { value, source, at: row.at ?? "", byPerson: Boolean(row.person) };
}

function measure(db: Database, raw: Record<string, unknown>, where: string, errors: string[]): Measure {
  const name = line(raw.name, 40);
  const at = `${where} · ${name || "이름 없는 지표"}`;
  if (!name) errors.push(`${at}: 지표 이름이 필요합니다.`);
  const now = reading(db, raw.value, raw.source, at, errors);
  const before = reading(db, raw.previous, raw.previous_source, `${at}(지난 값)`, errors);
  const missing = line(raw.missing, 160);
  const how = line(raw.how, 160);
  if (figure(raw.value) === null && (!missing || !how)) {
    errors.push(`${at}: 값이 없으면 missing(못 읽은 까닭)과 how(누가 어떻게 잴지)를 모두 적으세요. 0이나 짐작으로 채우지 마세요.`);
  }
  return {
    name,
    unit: line(raw.unit, 12),
    window: line(raw.window, 20),
    better: raw.better === "down" ? "down" : "up",
    now,
    before,
    target: reading(db, raw.target, raw.target_source, `${at}(목표치)`, errors),
    targetBy: line(raw.target_by, 20),
    missing,
    how,
  };
}

/** Check and read `results`. Every problem is told at once, so one retry is enough. */
export function readResults(db: Database, raw: unknown): ResultsReport {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new RequestValidationError("results must be an object");
  const body = raw as Record<string, unknown>;
  const errors: string[] = [];
  const headline = line(body.headline, 160);
  if (!headline) errors.push("headline: 결론 한 문장이 필요합니다.");
  const areas = list(body.areas).slice(0, MAX_AREAS).map((row, index): Area => {
    const name = line(row.name, 40);
    const where = name || `분야 ${index + 1}`;
    if (!name) errors.push(`${where}: 이름이 필요합니다.`);
    const measures = list(row.measures).slice(0, MAX_MEASURES).map((entry) => measure(db, entry, where, errors));
    if (!measures.length) errors.push(`${where}: 결과 지표가 하나는 필요합니다. 발행 수 같은 활동 수는 activity에 적으세요.`);
    const next = list(row.next).slice(0, MAX_NEXT).map((step) => ({ what: line(step.what, 200), owner: line(step.owner, 40), due: line(step.due, 30) })).filter((step) => step.what);
    if (!next.length) errors.push(`${where}: 다음 수(next)가 하나는 필요합니다.`);
    for (const step of next) if (!step.owner || !step.due) errors.push(`${where}: 다음 수 "${step.what.slice(0, 30)}"에 담당(owner)과 날짜(due)가 필요합니다.`);
    return {
      name,
      goal: line(row.goal, 200),
      measures,
      meaning: line(row.meaning, 400),
      worked: line(row.worked, 300),
      failed: line(row.failed, 300),
      activity: line(row.activity, 300),
      next,
    };
  });
  if (!areas.length) errors.push("areas: 분야가 하나는 필요합니다.");
  const decisions = list(body.decisions).slice(0, MAX_DECISIONS).map((row) => ({
    question: line(row.question, 200),
    recommend: line(row.recommend, 200),
    by: line(row.by, 30),
  })).filter((row) => row.question);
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
  if (!TOTALS.has(m.window) || !m.now || !m.before || m.target === null || !moved || moved <= 0 || standing(m) !== "closer") return null;
  const apart = (Date.parse(m.now.at) - Date.parse(m.before.at)) / DAY_MS;
  if (!(apart >= PACE_MIN_DAYS)) return null;
  const days = Math.ceil(Math.abs(m.target.value - m.now.value) / (moved / apart));
  return days <= PACE_MAX_DAYS ? days : null;
}

function num(value: number): string {
  return value.toLocaleString("ko-KR", { maximumFractionDigits: 2 });
}

function withUnit(value: number, m: Measure): string {
  return `${num(value)}${m.unit}`;
}

function measureName(m: Measure): string {
  return m.window ? `${m.name}(${m.window})` : m.name;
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
  const m = leading(area);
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

const PAGE_CSS = [
  ".rr{word-break:keep-all;overflow-wrap:anywhere}",
  ".rr .stand{display:grid;gap:0;margin:0;padding:0;list-style:none}",
  ".rr .stand li{display:grid;grid-template-columns:1fr auto;gap:2px 10px;padding:9px 0;border-bottom:1px solid var(--grid)}",
  ".rr .stand li:last-child{border-bottom:0}",
  ".rr .stand b{font-size:14.5px}",
  ".rr .stand .fig{grid-column:1/-1;color:var(--ink2);font-size:13px}",
  ".rr .tag{font-size:12px;font-weight:600;color:var(--ink2);white-space:nowrap}",
  ".rr .tag.good{color:var(--pos)}.rr .tag.bad{color:var(--neg)}",
  ".rr .goal{color:var(--ink2);margin:0 0 12px}",
  ".rr .m{margin:14px 0}",
  ".rr .m .top{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}",
  ".rr .m .v{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}",
  ".rr .m .d{font-size:12.5px;color:var(--ink2)}",
  ".rr .bar{height:8px;border-radius:4px;background:var(--grid);margin:6px 0 4px;overflow:hidden}",
  ".rr .bar i{display:block;height:100%;border-radius:4px;background:var(--s1)}",
  ".rr dl{margin:12px 0 0;display:grid;grid-template-columns:4.8em 1fr;gap:6px 10px;font-size:13.5px}",
  ".rr dt{color:var(--ink2);font-weight:600;white-space:nowrap}.rr dd{margin:0}",
  ".rr ol.ask{margin:0;padding-left:20px}.rr ol.ask li{margin:8px 0}",
].join("");

const GOOD: ReadonlySet<Standing> = new Set(["reached", "closer"]);

function tag(s: Standing): string {
  return `<span class="tag${GOOD.has(s) ? " good" : s === "away" ? " bad" : ""}">${STANDING_LABEL[s]}</span>`;
}

function measureHtml(m: Measure, timeZone: string): string {
  if (!m.now) {
    return `<div class="m"><div class="top"><b>${esc(measureName(m))}</b>${tag("unread")}</div><div class="d">${esc(m.missing)}</div><div class="d">잴 방법: ${esc(m.how)}</div></div>`;
  }
  const full = share(m);
  const days = daysToTarget(m);
  const facts = [
    sinceText(m, timeZone) || "견줄 지난 값이 없음",
    `${day(m.now.at, timeZone)} 기록`,
    days === null ? "" : `지금 속도면 약 ${num(days)}일 뒤 목표`,
  ].filter(Boolean).join(" · ");
  return [
    `<div class="m"><div class="top"><b>${esc(measureName(m))}</b>${tag(standing(m))}</div>`,
    `<div class="top"><span class="v">${esc(withUnit(m.now.value, m))}</span><span class="d">${esc(targetText(m))}</span></div>`,
    full === null ? "" : `<div class="bar" role="img" aria-label="목표의 ${Math.round(full)}%"><i style="width:${full.toFixed(1)}%"></i></div>`,
    `<div class="d">${full === null ? "" : `목표의 ${Math.round(full)}% · `}${esc(facts)}</div></div>`,
  ].join("");
}

function areaHtml(area: Area, timeZone: string): string {
  const said = ([["뜻", area.meaning], ["통한 것", area.worked], ["안 통한 것", area.failed]] as const).filter(([, text]) => text);
  return [
    `<section class="panel"><h2>${esc(area.name)}</h2>`,
    `<p class="goal">${area.goal ? `목표: ${esc(area.goal)}` : "정해진 목표가 없습니다."}</p>`,
    ...area.measures.map((m) => measureHtml(m, timeZone)),
    said.length ? `<dl>${said.map(([label, text]) => `<dt>${label}</dt><dd>${esc(text)}</dd>`).join("")}</dl>` : "",
    `<dl>${area.next.map((step, at) => `<dt>${at ? "" : "다음 수"}</dt><dd>${esc(step.what)} <span class="note">${esc(`${step.owner}, ${step.due}`)}</span></dd>`).join("")}</dl>`,
    "</section>",
  ].join("");
}

const RECORD_LABEL: Record<string, string> = { state: "기록", message: "메시지", task: "업무", schedule: "일정", approval: "결정" };

/** "state:12" as a person reads it: "기록 #12". */
function sourceLabel(source: string): string {
  const [kind, id] = source.split(":");
  return `${RECORD_LABEL[kind]} #${id}`;
}

function sourcesOf(report: ResultsReport): string[] {
  return report.areas.flatMap((area) => area.measures.filter((m) => m.now).map((m) =>
    `${area.name} ${measureName(m)}: ${[m.before, m.now].flatMap((read) => (read ? [sourceLabel(read.source)] : [])).join(" → ")}${m.target ? `, 목표 ${sourceLabel(m.target.source)}` : ""}`));
}

export function resultsHtml(report: ResultsReport, title: string, timeZone: string): string {
  const activity = report.areas.filter((area) => area.activity);
  return [
    `<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>${esc(title)}</title><style>${PAGE_CSS}</style></head><body><div class="wrap rr">`,
    `<header><h1>${esc(report.headline)}</h1><div class="sub">${esc([title, report.period].filter(Boolean).join(" · "))}</div></header>`,
    `<section class="panel"><ul class="stand">${report.areas.map((area) => `<li><b>${esc(area.name)}</b>${tag(standing(leading(area)))}<span class="fig">${esc(areaLine(area))}</span></li>`).join("")}</ul></section>`,
    report.decisions.length
      ? `<section class="panel"><h2>정하실 일 ${report.decisions.length}건</h2><ol class="ask">${report.decisions.map((row) => `<li><b>${esc(row.question)}</b>${row.by ? ` <span class="note">${esc(row.by)}까지</span>` : ""}${row.recommend ? `<div>추천: ${esc(row.recommend)}</div>` : ""}</li>`).join("")}</ol></section>`
      : "",
    ...report.areas.map((area) => areaHtml(area, timeZone)),
    activity.length ? `<details class="card"><summary>그동안 한 일</summary><ul class="bul">${activity.map((area) => `<li><b>${esc(area.name)}</b>: ${esc(area.activity)}</li>`).join("")}</ul></details>` : "",
    `<details class="card"><summary>숫자의 출처</summary><ul class="bul">${sourcesOf(report).map((row) => `<li>${esc(row)}</li>`).join("")}</ul></details>`,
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
        out.push(`- **${measureName(m)}** 못 읽음: ${m.missing} 잴 방법: ${m.how}`);
        continue;
      }
      const days = daysToTarget(m);
      const since = sinceText(m, timeZone);
      out.push(`- **${measureName(m)} ${withUnit(m.now.value, m)}** ${[`${STANDING_LABEL[standing(m)]}.`, [targetText(m), since].filter(Boolean).join(", ")].filter(Boolean).join(" ")}${days === null ? "" : `, 지금 속도면 약 ${num(days)}일 뒤 목표`}`);
    }
    out.push("");
    for (const [label, text] of [["뜻", area.meaning], ["통한 것", area.worked], ["안 통한 것", area.failed]]) if (text) out.push(`- **${label}:** ${text}`);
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
export function buildResultsReport(db: Database, raw: unknown, titleRaw: unknown, timeZone: string): Record<string, unknown> {
  const report = readResults(db, raw);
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
