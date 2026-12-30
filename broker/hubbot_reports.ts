// HubBot reports: persistent Markdown/HTML report CRUD, the serve-time base
// stylesheet, and signed HTML view URLs. Runtime dependencies (SQLite handle,
// hub token, SSE delta emitter) are injected via HubBotReportsDeps so this
// module never imports the broker directly.

import type { Database } from "bun:sqlite";
import { createHmac, timingSafeEqual } from "node:crypto";

import { RequestValidationError } from "./link_preview";
import { buildResultsReport, type Department } from "./results_report";

export interface HubBotReportsDeps {
  db: Database;
  hubToken: string;
  emitDelta: (name: string, data: unknown) => unknown;
  timeZone: () => string;
  departments: () => Department[];
}

export function createHubBotReportsModule(deps: HubBotReportsDeps) {
  const { db, hubToken: HUB_TOKEN, emitDelta, timeZone, departments } = deps;

  // --- HubBot reports (T1) --------------------------------------------------
  //
  // CRUD surface for persistent Markdown reports. Validation mirrors the
  // memories/shared-states style (RequestValidationError -> HTTP 400) and
  // mutations run inside a single SQLite transaction, then announce themselves
  // over SSE via `hubbot_reports_updated` so Web and Mobile stay in sync.

  const HUBBOT_REPORT_CATEGORIES = new Set(["briefing", "analysis", "incident", "progress", "decision", "general"]);
  const HUBBOT_REPORT_STATUSES = new Set(["published", "archived"]);
  const HUBBOT_REPORT_TITLE_MAX = 240;
  const HUBBOT_REPORT_BODY_MAX = 200_000;
  // HTML bodies (T1 html-reports) are larger than Markdown but still bounded so
  // a runaway generator can never bloat the SQLite row or the JSON payloads.
  const HUBBOT_REPORT_BODY_HTML_MAX = 400_000;

  // --- HubBot report base design system (Track H1) ---------------------------
  //
  // Warm editorial consulting stylesheet injected into every served HTML report
  // (GET /api/hubbot/reports/:id/html). The base rules are intentionally lenient
  // (class-scoped, low specificity) and are injected at the START of `<head>` so
  // any author `<style>` that follows can override them cleanly. Storage stays
  // raw: injection happens only at serve time, never in the persisted row.
  const HUBBOT_REPORT_BASE_CSS = [
    ":root{color-scheme:light;--bg:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;--grid:#e1e0d9;--axis:#c3c2b7;--s1:#0f766e;--s2:#eb6834;--s3:#2a78d6;--neg:#d03b3b;--pos:#006300;--border:rgba(11,11,11,.10)}",
    "@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--muted:#8e8c85;--grid:#2c2c2a;--axis:#383835;--s1:#2dd4bf;--s2:#e06a38;--s3:#4b96ef;--neg:#e66767;--pos:#22c55e;--border:rgba(255,255,255,.10)}}",
    "*{box-sizing:border-box}",
    "body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 system-ui,-apple-system,BlinkMacSystemFont,\"Segoe UI\",\"Apple SD Gothic Neo\",\"Noto Sans KR\",sans-serif;-webkit-text-size-adjust:100%}",
    ".wrap{max-width:1080px;margin:0 auto;padding:20px 16px 56px}",
    "header{display:flex;justify-content:space-between;align-items:flex-end;gap:8px 12px;flex-wrap:wrap;margin-bottom:14px}",
    "header>h1,header>.sub{flex:1 1 100%}",
    "h1{font-size:22px;margin:0 0 2px;letter-spacing:-.01em}",
    "h2{font-size:17px;margin:30px 0 4px}",
    ".panel h2:first-child{margin-top:0;margin-bottom:10px}",
    ".sub{color:var(--ink2);font-size:12.5px}",
    ".badge{border:1px solid var(--axis);border-radius:999px;padding:2px 10px;font-size:12px;color:var(--ink2)}",
    ".kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:12px 0 4px}",
    ".kpi{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px 14px}",
    ".kl{color:var(--ink2);font-size:12px}",
    ".kv{font-size:28px;font-weight:700;margin:2px 0;font-variant-numeric:tabular-nums}",
    ".ks{color:var(--muted);font-size:12px}",
    ".kpi .ks.ks2{margin-top:6px;padding-top:6px;border-top:1px dashed var(--axis);color:var(--neg);font-weight:600}",
    ".kpi .ks.ks2.ok{color:var(--pos)}",
    ".panel{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:14px 16px;margin-top:10px}",
    ".grid2{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);gap:14px;align-items:start}",
    "@media(max-width:860px){.grid2{grid-template-columns:minmax(0,1fr)}}",
    ".tw{overflow-x:auto}",
    "table{border-collapse:collapse;width:100%;font-size:13px}",
    "th,td{padding:7px 6px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}",
    "th:first-child,td:first-child{text-align:left}",
    ".wd td:nth-child(2),.wd th:nth-child(2){text-align:left;white-space:normal}",
    "th{color:var(--ink2);font-weight:600;font-size:12px}",
    "td{font-variant-numeric:tabular-nums}",
    "tr.tot td{border-top:1px solid var(--axis);font-weight:700}",
    ".num.neg{color:var(--neg);font-weight:600}",
    ".num.pos{color:var(--pos);font-weight:600}",
    ".chart{width:100%;height:auto;display:block}",
    ".chart .grid{stroke:var(--grid);stroke-width:1}",
    ".chart .axis{fill:var(--muted);font-size:11px}",
    ".chart .val{fill:var(--ink2);font-size:11px;font-variant-numeric:tabular-nums;font-weight:600}",
    ".b1{fill:var(--s1)}.b2{fill:var(--s2)}.b3{fill:var(--axis)}.b4{fill:var(--s3)}.b5{fill:var(--neg)}",
    ".chart polyline{fill:none;stroke-linecap:round;stroke-linejoin:round}",
    ":where(.chart) polyline:not([class]):not([stroke]){stroke:var(--s1);stroke-width:2.5}",
    ".l1,.l2,.l3,.l4,.l5{fill:none;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}.l1{stroke:var(--s1)}.l2{stroke:var(--s2)}.l3{stroke:var(--axis)}.l4{stroke:var(--s3)}.l5{stroke:var(--neg)}",
    ".ring{fill:none;stroke-linecap:round}",
    ".legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--ink2);margin-top:8px}",
    ".sw{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px;background:var(--s1)}",
    ".sw.b2{background:var(--s2)}.sw.b3{background:var(--axis)}.sw.b4{background:var(--s3)}.sw.b5{background:var(--neg)}",
    ".note{color:var(--ink2);font-size:12.5px}",
    ".bul{margin:8px 0 0;padding-left:18px;font-size:13px;color:var(--ink2)}",
    ".bul li{margin:5px 0}",
    ".bul b{color:var(--ink)}",
    "details.card{border:1px solid var(--grid);border-radius:8px;padding:0 12px;margin-top:10px;background:var(--bg)}",
    "details.card summary{font-weight:600;font-size:13.5px;color:var(--ink);padding:10px 0;cursor:pointer}",
    "details.card[open] summary{border-bottom:1px solid var(--grid);margin-bottom:8px}",
    "footer{margin-top:28px;color:var(--muted);font-size:12px}",
    "@media(max-width:480px){.wrap{padding:14px 10px 40px}.panel{padding:10px}table{font-size:12px}th,td{padding:5px 4px}h1{font-size:19px}.kv{font-size:24px}}",
    "@media print{body{background:#fff}.panel,.kpi{break-inside:avoid}}",
  ].join("");

  // Pure, idempotent injection. Complete documents get the viewport meta (when
  // missing) plus the base stylesheet as the first elements inside `<head>` (so
  // author `<style>` rules that come later win on equal specificity). HTML
  // fragments without a `<head>` are wrapped in a complete HTML5 document so
  // mobile browsers receive charset and viewport meta instead of a
  // desktop-zoomed page. Runs are skipped when the marker is already present.
  function injectHubBotReportBaseStyles(rawHtml: string): string {
    if (!rawHtml || rawHtml.includes("data-openhubbot-report-base")) return rawHtml;
    const styleTag = `<style data-openhubbot-report-base="1">${HUBBOT_REPORT_BASE_CSS}</style>`;
    const viewportTag = `<meta name="viewport" content="width=device-width,initial-scale=1">`;
    const viewport = /<meta\s[^>]*name=(['"])viewport\1/i.test(rawHtml) ? "" : viewportTag;
    const headMatch = /<head(\s[^>]*)?>/i.exec(rawHtml);
    if (headMatch) {
      const insertAt = headMatch.index + headMatch[0].length;
      return `${rawHtml.slice(0, insertAt)}${viewport}${styleTag}${rawHtml.slice(insertAt)}`;
    }
    // Fragment (no <head>, no <html>): wrap in a full HTML5 document.
    if (!/<html(\s[^>]*)?>/i.test(rawHtml)) {
      return `<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">${viewport}${styleTag}</head><body>${rawHtml}</body></html>`;
    }
    // `<html>` shell without `<head>`: keep the prefix injection (no nesting).
    return `${viewport}${styleTag}${rawHtml}`;
  }

  // Signed `html_view_url` lifetime: short-lived share links (24h TTL).
  const HUBBOT_REPORT_HTML_TTL_MS = 24 * 60 * 60 * 1000;

  type HubBotReportRow = {
    id: number;
    hub_id: string;
    title: string;
    summary: string;
    category: string;
    body_md: string;
    body_html: string;
    format: string;
    sections_json: string;
    status: string;
    room_id: string;
    source_message_id: number | null;
    task_id: number | null;
    bot_id: string;
    created_by: string;
    created_at: string;
    updated_at: string;
  };

  function normalizeHubBotReportCategory(raw: unknown): string {
    const value = typeof raw === "string" ? raw.trim().toLowerCase() : "";
    if (HUBBOT_REPORT_CATEGORIES.has(value)) return value;
    // Unknown or missing categories fall back to the schema default so the
    // stored enum stays closed without rejecting caller typos.
    return "briefing";
  }

  // `format` defaults to 'markdown'; an HTML body without an explicit format
  // self-describes as 'html'. Explicit junk is rejected like `status`.
  function normalizeHubBotReportFormat(raw: unknown, hasHtml: boolean): string {
    const value = typeof raw === "string" ? raw.trim().toLowerCase() : "";
    if (value === "html" || value === "markdown") return value;
    if (value) throw new RequestValidationError("format must be 'markdown' or 'html'");
    return hasHtml ? "html" : "markdown";
  }

  // --- Signed HTML view URLs (T1) -------------------------------------------
  //
  // `GET /api/hubbot/reports/:id/html` accepts the standard hub auth OR a
  // short-lived HMAC-SHA256 signature (`?exp=<unix-seconds>&sig=<hex>`)
  // derived from the hub token, so report bodies can be shared as plain
  // `text/html` without leaking the token itself.

  // Resolve the origin embedded in report `html_view_url` links. The broker is
  // usually reached on a loopback bind (e.g. peers-hubbot -> 127.0.0.1:7899), so
  // a naive `url.origin` would hand out links that break outside the box. An
  // explicitly configured public URL wins, then trusted proxy forward headers,
  // then the request URL's own origin.
  function reportHtmlViewOrigin(req: Request, url: URL): string {
    const configured = (process.env.CLAUDE_PEERS_PUBLIC_URL ?? process.env.PEERS_PUBLIC_URL ?? "").trim();
    if (configured) {
      try {
        const parsed = new URL(configured);
        if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.origin;
      } catch {}
    }
    const firstHeaderValue = (name: string): string => (req.headers.get(name) ?? "").split(",")[0].trim();
    const proto = firstHeaderValue("X-Forwarded-Proto").toLowerCase();
    const host = firstHeaderValue("X-Forwarded-Host");
    if ((proto === "http" || proto === "https") && host && !/[\s/]/.test(host)) {
      try {
        const forwarded = new URL(`${proto}://${host}`);
        // Round-trip check rejects junk like userinfo (`evil@real.host`) or
        // malformed ports that URL parsing would silently rewrite.
        if (forwarded.host === host) return forwarded.origin;
      } catch {}
    }
    return url.origin;
  }

  function hubBotReportHtmlSignature(reportId: number, exp: number): string {
    return createHmac("sha256", HUB_TOKEN).update(`${reportId}.${exp}`).digest("hex");
  }

  function hubBotReportHtmlViewUrl(reportId: number, origin: string): string {
    const exp = Math.floor(Date.now() / 1000) + Math.floor(HUBBOT_REPORT_HTML_TTL_MS / 1000);
    const sig = hubBotReportHtmlSignature(reportId, exp);
    return `${origin}/api/hubbot/reports/${reportId}/html?exp=${exp}&sig=${sig}`;
  }

  function verifyHubBotReportHtmlSignature(reportId: number, url: URL): boolean {
    const expRaw = url.searchParams.get("exp") ?? "";
    const sigRaw = url.searchParams.get("sig") ?? "";
    if (!/^[0-9]{1,12}$/.test(expRaw) || !/^[0-9a-fA-F]{16,128}$/.test(sigRaw)) return false;
    const exp = Number(expRaw);
    if (exp * 1000 < Date.now()) return false;
    const expected = Buffer.from(hubBotReportHtmlSignature(reportId, exp), "utf8");
    const actual = Buffer.from(sigRaw.toLowerCase(), "utf8");
    return actual.length === expected.length && timingSafeEqual(actual, expected);
  }

  function parseHubBotReportSections(raw: string): unknown[] {
    try {
      const parsed = JSON.parse(raw) as unknown;
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function hubBotReportRow(id: number): HubBotReportRow | null {
    return (db.query("SELECT * FROM hubbot_reports WHERE id = ?").get(id) as HubBotReportRow | undefined) ?? null;
  }

  function hubBotReportToPublic(
    row: HubBotReportRow,
    opts?: { includeBody?: boolean; htmlViewOrigin?: string },
  ): Record<string, unknown> {
    const sections = parseHubBotReportSections(row.sections_json);
    const base: Record<string, unknown> = {
      id: row.id,
      hub_id: row.hub_id,
      title: row.title,
      summary: row.summary,
      category: row.category,
      status: row.status,
      format: row.format,
      has_html: Boolean(row.body_html),
      room_id: row.room_id,
      source_message_id: row.source_message_id,
      task_id: row.task_id,
      bot_id: row.bot_id,
      created_by: row.created_by,
      created_at: row.created_at,
      updated_at: row.updated_at,
      body_len: row.body_md.length,
      sections_count: sections.length,
    };
    if (row.body_html && opts?.htmlViewOrigin) {
      base.html_view_url = hubBotReportHtmlViewUrl(row.id, opts.htmlViewOrigin);
    }
    if (opts?.includeBody) {
      base.body_md = row.body_md;
      base.body_html = row.body_html;
      // What a viewer draws when it doesn't open the signed page: same styles.
      if (row.body_html) base.view_html = injectHubBotReportBaseStyles(row.body_html);
      base.sections = sections;
    }
    return base;
  }

  function hubBotReportIdParam(raw: string): number {
    const id = Number(raw);
    if (!Number.isInteger(id) || id <= 0) throw new RequestValidationError("report id must be a positive integer");
    return id;
  }

  function requiredHubBotReportTitle(raw: unknown): string {
    if (typeof raw !== "string") throw new RequestValidationError("title must be a non-empty string");
    const title = raw.trim();
    if (!title) throw new RequestValidationError("title must be a non-empty string");
    if (title.length > HUBBOT_REPORT_TITLE_MAX) {
      throw new RequestValidationError(`title must be at most ${HUBBOT_REPORT_TITLE_MAX} characters`);
    }
    return title;
  }

  function optionalHubBotReportText(raw: unknown, field: string, max: number): string {
    if (raw === undefined || raw === null) return "";
    if (typeof raw !== "string") throw new RequestValidationError(`${field} must be a string`);
    if (raw.length > max) throw new RequestValidationError(`${field} must be at most ${max} characters`);
    return raw;
  }

  function normalizeHubBotReportActor(raw: unknown, fallback: string): string {
    const value = typeof raw === "string" ? raw.trim() : "";
    return value || fallback;
  }

  function optionalHubBotReportId(raw: unknown): number | null {
    if (raw === undefined || raw === null || raw === "") return null;
    const value = Number(raw);
    // Mirrors the memories ledger: non-numeric or non-integer ids degrade to
    // null instead of poisoning the row.
    return Number.isInteger(value) && value > 0 ? value : null;
  }

  function optionalHubBotReportSections(raw: unknown): string | null {
    if (raw === undefined || raw === null) return null;
    if (!Array.isArray(raw)) throw new RequestValidationError("sections must be an array");
    return JSON.stringify(raw);
  }

  function listHubBotReports(
    filters: Record<string, unknown>,
    htmlViewOrigin?: string,
  ): { ok: boolean; reports: Array<Record<string, unknown>> } {
    const clauses: string[] = [];
    const params: (string | number)[] = [];
    const q = typeof filters.q === "string" ? filters.q.trim().toLowerCase() : "";
    if (q) {
      clauses.push("(lower(title) LIKE ? OR lower(summary) LIKE ? OR lower(body_md) LIKE ?)");
      for (let i = 0; i < 3; i++) params.push(`%${q}%`);
    }
    const category = typeof filters.category === "string" ? filters.category.trim().toLowerCase() : "";
    if (category) {
      if (!HUBBOT_REPORT_CATEGORIES.has(category)) throw new RequestValidationError("invalid report category");
      clauses.push("category = ?");
      params.push(category);
    }
    const roomId = typeof filters.room_id === "string" ? filters.room_id.trim() : "";
    if (roomId) { clauses.push("room_id = ?"); params.push(roomId); }
    const status = typeof filters.status === "string" && filters.status.trim() ? filters.status.trim().toLowerCase() : "published";
    if (status !== "all") {
      if (!HUBBOT_REPORT_STATUSES.has(status)) throw new RequestValidationError("invalid report status");
      clauses.push("status = ?");
      params.push(status);
    }
    const limitRaw = filters.limit;
    const limitNumber = limitRaw === undefined || limitRaw === null || limitRaw === "" ? 30 : Number(limitRaw);
    const limit = Number.isFinite(limitNumber) ? Math.min(100, Math.max(1, Math.trunc(limitNumber))) : 30;
    const includeBody = filters.include_body === "1" || filters.include_body === "true" || filters.include_body === 1 || filters.include_body === true;
    const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
    const rows = db.query(`SELECT * FROM hubbot_reports ${where} ORDER BY created_at DESC, id DESC LIMIT ?`)
      .all(...params, limit) as HubBotReportRow[];
    return { ok: true, reports: rows.map((row) => hubBotReportToPublic(row, { includeBody, htmlViewOrigin })) };
  }

  function createHubBotReport(input: Record<string, unknown>): HubBotReportRow {
    // `results` is the one kind the hub writes itself, from checked figures.
    const body = input.results === undefined
      ? input
      : { ...input, ...buildResultsReport(db, input.results, input.title, timeZone(), departments()) };
    const title = requiredHubBotReportTitle(body.title);
    const summary = optionalHubBotReportText(body.summary, "summary", 6_000);
    const bodyMd = optionalHubBotReportText(body.body_md, "body_md", HUBBOT_REPORT_BODY_MAX);
    const bodyHtml = optionalHubBotReportText(body.body_html, "body_html", HUBBOT_REPORT_BODY_HTML_MAX);
    const format = normalizeHubBotReportFormat(body.format, Boolean(bodyHtml));
    // Fail-closed empty-HTML guard (Track H1): `format=html` without a real
    // body would persist a 0-byte/whitespace report that 404s at the HTML view.
    if (format === "html" && bodyHtml.trim() === "") {
      throw new RequestValidationError("body_html is required when format is html");
    }
    const category = normalizeHubBotReportCategory(body.category);
    const sectionsJson = optionalHubBotReportSections(body.sections) ?? "[]";
    const roomId = typeof body.room_id === "string" ? body.room_id.trim() : "";
    const sourceMessageId = optionalHubBotReportId(body.source_message_id);
    const taskId = optionalHubBotReportId(body.task_id);
    const botId = normalizeHubBotReportActor(body.bot_id, "hubbot");
    const createdBy = normalizeHubBotReportActor(body.created_by, "hubbot");
    const now = new Date().toISOString();
    const tx = db.transaction(() => {
      const result = db.query(`INSERT INTO hubbot_reports
      (hub_id, title, summary, category, body_md, body_html, format, sections_json, status, room_id, source_message_id, task_id, bot_id, created_by, created_at, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
        .run("default", title, summary, category, bodyMd, bodyHtml, format, sectionsJson, "published", roomId, sourceMessageId, taskId, botId, createdBy, now, now);
      return Number(result.lastInsertRowid);
    });
    const id = tx();
    emitDelta("hubbot_reports_updated", { action: "created", id, room_id: roomId });
    return hubBotReportRow(id)!;
  }

  function patchHubBotReport(id: number, body: Record<string, unknown>): HubBotReportRow | null {
    const current = hubBotReportRow(id);
    if (!current) return null;
    const fields: string[] = [];
    const values: (string | number)[] = [];
    if ("title" in body) { fields.push("title = ?"); values.push(requiredHubBotReportTitle(body.title)); }
    if ("summary" in body) { fields.push("summary = ?"); values.push(optionalHubBotReportText(body.summary, "summary", 6_000)); }
    if ("category" in body) { fields.push("category = ?"); values.push(normalizeHubBotReportCategory(body.category)); }
    if ("body_md" in body) { fields.push("body_md = ?"); values.push(optionalHubBotReportText(body.body_md, "body_md", HUBBOT_REPORT_BODY_MAX)); }
    if ("body_html" in body || "format" in body) {
      const bodyHtml = "body_html" in body
        ? optionalHubBotReportText(body.body_html, "body_html", HUBBOT_REPORT_BODY_HTML_MAX)
        : current.body_html;
      fields.push("body_html = ?");
      values.push(bodyHtml);
      // Auto-set 'html' when an HTML body arrives without an explicit format.
      fields.push("format = ?");
      values.push(normalizeHubBotReportFormat("format" in body ? body.format : undefined, Boolean(bodyHtml)));
    }
    if ("sections" in body) {
      const sectionsJson = optionalHubBotReportSections(body.sections);
      if (sectionsJson !== null) { fields.push("sections_json = ?"); values.push(sectionsJson); }
    }
    if ("status" in body) {
      const status = typeof body.status === "string" ? body.status.trim().toLowerCase() : "";
      if (!HUBBOT_REPORT_STATUSES.has(status)) throw new RequestValidationError("invalid report status");
      fields.push("status = ?"); values.push(status);
    }
    if (fields.length) {
      fields.push("updated_at = ?");
      values.push(new Date().toISOString(), id);
      db.run(`UPDATE hubbot_reports SET ${fields.join(", ")} WHERE id = ?`, values);
    }
    const row = hubBotReportRow(id);
    if (row) emitDelta("hubbot_reports_updated", { action: "updated", id, room_id: row.room_id });
    return row;
  }

  function deleteHubBotReport(id: number): HubBotReportRow | null {
    const current = hubBotReportRow(id);
    if (!current) return null;
    db.run("DELETE FROM hubbot_reports WHERE id = ?", [id]);
    emitDelta("hubbot_reports_updated", { action: "deleted", id, room_id: current.room_id });
    return current;
  }

  return {
    injectHubBotReportBaseStyles,
    reportHtmlViewOrigin,
    verifyHubBotReportHtmlSignature,
    hubBotReportRow,
    hubBotReportToPublic,
    hubBotReportIdParam,
    listHubBotReports,
    createHubBotReport,
    patchHubBotReport,
    deleteHubBotReport,
  };
}
