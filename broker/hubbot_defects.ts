// HubBot runtime defect reports: `hubbot_defect_reports` ledger (DDL + CRUD)
// and background GitHub issue filing. Runtime dependencies (SQLite handle and
// broker.remote-hub.ts helpers) are injected via HubBotDefectsDeps so this
// module never imports the broker directly.

import type { Database } from "bun:sqlite";
import { createHash } from "node:crypto";

import { redactSecrets } from "../hubbot_auth";
import { RequestValidationError } from "./link_preview";

export interface HubBotDefectsDeps {
  db: Database;
  hubBotRustSecretValues: () => string[];
  hasOwnKey: (body: Record<string, unknown>, key: string) => boolean;
}

export function createHubBotDefectsModule(deps: HubBotDefectsDeps) {
  const { db, hubBotRustSecretValues, hasOwnKey } = deps;

  // --- HubBot runtime defect ledger (auto GitHub-issue pipeline) ---
  // Every HubBot system/API/schema block observed in production lands here
  // exactly once per deterministic fingerprint; occurrences accumulate and the
  // row is promoted to `filed` once a GitHub improvement issue exists.
  db.run(`
  CREATE TABLE IF NOT EXISTS hubbot_defect_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    tool_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    occurrences INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    github_issue_number INTEGER,
    github_issue_url TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
  )
`);
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_defect_reports_status ON hubbot_defect_reports(status, updated_at DESC, id DESC)");

  type HubBotDefectStatus = "pending" | "filed" | "resolved";

  interface HubBotDefectRow {
    id: number;
    fingerprint: string;
    source: string;
    tool_name: string;
    summary: string;
    detail: string;
    occurrences: number;
    status: HubBotDefectStatus;
    github_issue_number: number | null;
    github_issue_url: string | null;
    created_at: string;
    updated_at: string;
  }

  const HUBBOT_DEFECT_STATUSES = new Set<HubBotDefectStatus>(["pending", "filed", "resolved"]);
  const HUBBOT_DEFECT_SUMMARY_MAX_CHARS = 240;
  const HUBBOT_DEFECT_DETAIL_MAX_CHARS = 4_000;
  const HUBBOT_DEFECT_SOURCE_MAX_CHARS = 120;
  const HUBBOT_DEFECT_TOOL_MAX_CHARS = 120;
  const HUBBOT_DEFECT_LIST_DEFAULT_LIMIT = 50;
  const HUBBOT_DEFECT_LIST_MAX_LIMIT = 200;
  const HUBBOT_DEFECT_GITHUB_DEFAULT_REPO = "insightflo/openhubbot";
  const HUBBOT_DEFECT_GITHUB_LABELS = ["bug", "hubbot-defect", "auto-reported"];
  const HUBBOT_DEFECT_GITHUB_REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

  function hubBotDefectToPublic(row: HubBotDefectRow): Record<string, unknown> {
    return {
      id: row.id,
      fingerprint: row.fingerprint,
      source: row.source,
      tool_name: row.tool_name,
      summary: row.summary,
      detail: row.detail,
      occurrences: row.occurrences,
      status: row.status,
      github_issue_number: row.github_issue_number,
      github_issue_url: row.github_issue_url,
      created_at: row.created_at,
      updated_at: row.updated_at,
    };
  }

  function getHubBotDefectRow(id: number): HubBotDefectRow | null {
    if (!Number.isInteger(id) || id <= 0) return null;
    return (db.query("SELECT * FROM hubbot_defect_reports WHERE id = ?").get(id) as HubBotDefectRow | null) ?? null;
  }

  /** Extra env-style secret shapes (KEY=value) the hubbot_auth redactor lacks. */
  const HUBBOT_DEFECT_ENV_SECRET_RE = /\b(claude_peers_hub_token|claude_peers_broker_auth|github_token|gh_token|hubbot_api_key|decision_api_key|api_?key|token|secret|password)(\s*[=:]\s*)(["'`]?[^\s"'`\n\r]{4,})/gi;

  /** Redacts every secret shape the broker knows (hub token, provider keys, ...). */
  function redactHubBotDefectText(input: unknown): string {
    const raw = typeof input === "string" ? input : (() => {
      try { return JSON.stringify(input); } catch { return String(input); }
    })();
    const envRedacted = raw.replace(HUBBOT_DEFECT_ENV_SECRET_RE, (_match, key: string, sep: string) => `${key}${sep}***REDACTED***`);
    return redactSecrets(envRedacted, hubBotRustSecretValues());
  }

  function hubBotDefectFingerprint(source: string, toolName: string, summary: string): string {
    const digest = createHash("sha256").update(`${source}\n${toolName}\n${summary}`).digest("hex").slice(0, 12);
    return `hubbot-defect:${source}:${toolName}:${digest}`;
  }

  function normalizeHubBotDefectSource(raw: unknown): string {
    const value = redactHubBotDefectText(typeof raw === "string" ? raw.trim() : "").slice(0, HUBBOT_DEFECT_SOURCE_MAX_CHARS);
    if (!value) throw new RequestValidationError("source must be 1..120 characters");
    if (!/^[a-z0-9-]+$/i.test(value)) throw new RequestValidationError("source must be alphanumeric with dashes");
    return value.toLowerCase();
  }

  function normalizeHubBotDefectToolName(raw: unknown): string {
    if (raw === undefined || raw === null) return "";
    return redactHubBotDefectText(typeof raw === "string" ? raw.trim() : String(raw)).slice(0, HUBBOT_DEFECT_TOOL_MAX_CHARS);
  }

  function normalizeHubBotDefectSummary(raw: unknown): string {
    const value = redactHubBotDefectText(typeof raw === "string" ? raw.trim() : "").slice(0, HUBBOT_DEFECT_SUMMARY_MAX_CHARS);
    if (!value) throw new RequestValidationError("summary must be 1..240 characters");
    return value;
  }

  function normalizeHubBotDefectDetail(raw: unknown): string {
    if (raw === undefined || raw === null) return "";
    return redactHubBotDefectText(typeof raw === "string" ? raw : String(raw)).trim().slice(0, HUBBOT_DEFECT_DETAIL_MAX_CHARS);
  }

  function hubBotDefectGitHubToken(): string {
    return (process.env.GITHUB_TOKEN || process.env.GH_TOKEN || "").trim();
  }

  function hubBotDefectGitHubRepo(): string {
    const repo = (process.env.GITHUB_ISSUE_REPO || HUBBOT_DEFECT_GITHUB_DEFAULT_REPO).trim();
    return HUBBOT_DEFECT_GITHUB_REPO_RE.test(repo) ? repo : "";
  }

  function buildHubBotDefectIssueTitle(defect: HubBotDefectRow): string {
    const title = `HubBot defect: ${defect.source}: ${defect.summary}`;
    return title.length <= 110 ? title : `${title.slice(0, 109)}…`;
  }

  function buildHubBotDefectIssueBody(defect: HubBotDefectRow): string {
    return [
      defect.fingerprint,
      "",
      "## HubBot runtime defect",
      "",
      `- **Source:** ${defect.source}`,
      `- **Tool:** ${defect.tool_name || "_unknown_"}`,
      `- **Occurrences:** ${defect.occurrences}`,
      `- **Summary:** ${defect.summary}`,
      "",
      "### Detail (redacted, bounded)",
      "",
      "```",
      defect.detail || "_no detail provided_",
      "```",
      "",
      "_Automatically filed by the peers broker `hubbot_defect_reports` ledger. "
      + "Use `scripts/github_auto_issue.py sync-hub-defects` to reconcile pending rows._",
    ].join("\n");
  }

  /**
   * Fail-quiet background GitHub REST filing for a freshly-inserted defect row.
   * Requires GITHUB_TOKEN/GH_TOKEN; a 201 response promotes the row to `filed`.
   * Never throws and never blocks the reporting request.
   */
  async function maybeFileDefectToGitHub(defect: HubBotDefectRow): Promise<void> {
    const token = hubBotDefectGitHubToken();
    if (!token) return;
    const repo = hubBotDefectGitHubRepo();
    if (!repo) return;
    const apiBase = (process.env.GITHUB_API_URL || "https://api.github.com").replace(/\/+$/, "");
    try {
      const response = await fetch(`${apiBase}/repos/${repo}/issues`, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "peers-broker-hubbot-defect-reporter",
        },
        body: JSON.stringify({
          title: buildHubBotDefectIssueTitle(defect),
          body: buildHubBotDefectIssueBody(defect),
          labels: [...HUBBOT_DEFECT_GITHUB_LABELS],
        }),
      });
      if (response.status !== 201) return;
      const data = await response.json().catch(() => null) as { number?: unknown; html_url?: unknown } | null;
      const issueNumber = data?.number;
      const issueUrl = data?.html_url;
      if (typeof issueNumber !== "number" || !Number.isInteger(issueNumber) || issueNumber <= 0) return;
      if (typeof issueUrl !== "string" || !issueUrl.trim()) return;
      db.run(
        "UPDATE hubbot_defect_reports SET status = 'filed', github_issue_number = ?, github_issue_url = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
        [issueNumber, issueUrl.trim(), new Date().toISOString(), defect.id],
      );
    } catch {
      /* Fail-quiet: background filing must never break defect reporting. */
    }
  }

  /**
   * Records (or deduplicates) a HubBot runtime defect report.
   *
   * Identical `(source, tool, summary)` triples share a fingerprint: repeats
   * increment `occurrences` and refresh `detail`/`updated_at` instead of adding
   * rows. Only brand-new pending rows trigger optional background GitHub filing
   * when a token is configured.
   */
  function recordHubBotDefect(input: Record<string, unknown>): { ok: true; deduplicated: boolean; defect: Record<string, unknown> } {
    const source = normalizeHubBotDefectSource(input.source);
    const toolName = normalizeHubBotDefectToolName(input.tool_name);
    const summary = normalizeHubBotDefectSummary(input.summary);
    const detail = normalizeHubBotDefectDetail(input.detail);
    const fingerprint = hubBotDefectFingerprint(source, toolName, summary);
    const now = new Date().toISOString();
    let deduplicated = false;
    let row: HubBotDefectRow | null = null;
    db.transaction(() => {
      const existing = db.query("SELECT * FROM hubbot_defect_reports WHERE fingerprint = ?").get(fingerprint) as HubBotDefectRow | null;
      if (existing) {
        db.run(
          "UPDATE hubbot_defect_reports SET occurrences = occurrences + 1, detail = ?, updated_at = ? WHERE id = ?",
          [detail, now, existing.id],
        );
        deduplicated = true;
        row = getHubBotDefectRow(existing.id);
      } else {
        const inserted = db.run(
          `INSERT INTO hubbot_defect_reports (fingerprint, source, tool_name, summary, detail, occurrences, status, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, 1, 'pending', ?, ?)`,
          [fingerprint, source, toolName, summary, detail, now, now],
        );
        row = getHubBotDefectRow(Number(inserted.lastInsertRowid));
      }
    })();
    if (!row) throw new Error("failed to record hubbot defect report");
    if (!deduplicated && hubBotDefectGitHubToken()) {
      void maybeFileDefectToGitHub(row).catch(() => { /* fail-quiet */ });
    }
    return { ok: true, deduplicated, defect: hubBotDefectToPublic(row) };
  }

  function listHubBotDefects(url: URL): { ok: true; defects: Array<Record<string, unknown>> } {
    const rawStatus = url.searchParams.get("status") ?? "";
    let status: HubBotDefectStatus | null = null;
    if (rawStatus.trim()) {
      const normalized = rawStatus.trim().toLowerCase() as HubBotDefectStatus;
      if (!HUBBOT_DEFECT_STATUSES.has(normalized)) {
        throw new RequestValidationError("status must be one of pending, filed, resolved");
      }
      status = normalized;
    }
    const rawLimit = Number(url.searchParams.get("limit"));
    const limit = Number.isFinite(rawLimit) && rawLimit > 0
      ? Math.min(Math.trunc(rawLimit), HUBBOT_DEFECT_LIST_MAX_LIMIT)
      : HUBBOT_DEFECT_LIST_DEFAULT_LIMIT;
    const rows = (status
      ? db.query("SELECT * FROM hubbot_defect_reports WHERE status = ? ORDER BY updated_at DESC, id DESC LIMIT ?").all(status, limit)
      : db.query("SELECT * FROM hubbot_defect_reports ORDER BY updated_at DESC, id DESC LIMIT ?").all(limit)) as HubBotDefectRow[];
    return { ok: true, defects: rows.map(hubBotDefectToPublic) };
  }

  function patchHubBotDefect(id: number, body: Record<string, unknown>): { ok: true; defect: Record<string, unknown> } | null {
    const existing = getHubBotDefectRow(id);
    if (!existing) return null;
    const fields: string[] = [];
    const values: Array<string | number | null> = [];
    if (hasOwnKey(body, "status")) {
      const rawStatus = typeof body.status === "string" ? body.status.trim().toLowerCase() : "";
      if (!HUBBOT_DEFECT_STATUSES.has(rawStatus as HubBotDefectStatus)) {
        throw new RequestValidationError("status must be one of pending, filed, resolved");
      }
      fields.push("status = ?");
      values.push(rawStatus);
    }
    if (hasOwnKey(body, "github_issue_number")) {
      const rawNumber = body.github_issue_number;
      if (rawNumber === null || rawNumber === "") {
        fields.push("github_issue_number = ?");
        values.push(null);
      } else {
        const parsed = Number(rawNumber);
        if (!Number.isInteger(parsed) || parsed <= 0) {
          throw new RequestValidationError("github_issue_number must be a positive integer or null");
        }
        fields.push("github_issue_number = ?");
        values.push(parsed);
      }
    }
    if (hasOwnKey(body, "github_issue_url")) {
      const rawUrl = typeof body.github_issue_url === "string" ? body.github_issue_url.trim() : "";
      if (rawUrl && !/^https:\/\//i.test(rawUrl)) {
        throw new RequestValidationError("github_issue_url must be an https:// URL");
      }
      fields.push("github_issue_url = ?");
      values.push(rawUrl || null);
    }
    if (!fields.length) {
      throw new RequestValidationError("patch must include status, github_issue_number or github_issue_url");
    }
    fields.push("updated_at = ?");
    values.push(new Date().toISOString(), existing.id);
    db.run(`UPDATE hubbot_defect_reports SET ${fields.join(", ")} WHERE id = ?`, values);
    const updated = getHubBotDefectRow(existing.id);
    if (!updated) throw new Error("failed to update hubbot defect report");
    return { ok: true, defect: hubBotDefectToPublic(updated) };
  }

  return { recordHubBotDefect, listHubBotDefects, patchHubBotDefect };
}
