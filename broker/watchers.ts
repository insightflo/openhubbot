// HubBot URL watchers subsystem, written clean-room for the watchers track.
// A watcher periodically fetches a public http(s) URL, reduces the response
// to a single fingerprinted value, and stays completely silent while the
// fingerprint is unchanged: an unchanged check costs zero LLM calls and zero
// wakeups. The first check records the baseline; only a later change bumps
// the trigger bookkeeping (inside one SQLite transaction), announces itself
// over SSE (`hubbot_watchers_updated`), and hands the factual delta to the
// injected `onWatcherTriggered` callback so HubBot's LLM can author any
// user-facing message. Runtime dependencies (SQLite handle, auth helpers,
// SSE fan-out) are injected via WatchersDeps so this module never imports
// the broker directly.

import { createHash } from "node:crypto";
import type { Database } from "bun:sqlite";

import { RequestValidationError, assertPublicHttpUrl } from "./link_preview";

export type WatcherRow = {
  id: number;
  hub_id: string;
  name: string;
  url: string;
  kind: string;
  json_path: string;
  interval_sec: number;
  enabled: number;
  room_id: string;
  target_bot_id: string;
  instruction: string;
  last_fingerprint: string;
  last_preview: string;
  last_status: number | null;
  last_error: string;
  last_checked_at: string | null;
  last_triggered_at: string | null;
  trigger_count: number;
  created_at: string;
  updated_at: string;
};

export interface WatchersDeps {
  db: Database;
  hubToken: string;
  validToken: (candidate: string) => boolean;
  verifyCloudflareAccess: (req: Request) => Promise<string | null>;
  /** The auth gate already resolved this request to the hub operator. */
  isHubAuthenticated: (req: Request) => boolean;
  normalizeRoomId: (value: unknown) => string | null;
  broadcast: (name: string, data: unknown) => void;
  onWatcherTriggered: (watcher: WatcherRow, prevPreview: string, nextPreview: string) => void;
}

export type WatcherCheckResult = {
  ok: boolean;
  checked: boolean;
  changed: boolean;
  triggered: boolean;
  fingerprint: string;
  preview: string;
  error?: string;
};

const WATCHER_KINDS = new Set([
  "http_hash",
  "http_json",
  "rss_atom",
  "github_releases",
  "github_issues",
]);
const WATCHERS_SSE_EVENT = "hubbot_watchers_updated";
const WATCHERS_DEFAULT_ROOM_ID = "direct:hubbot";
const WATCHERS_DEFAULT_TARGET_BOT_ID = "hubbot";
const WATCHERS_DEFAULT_INTERVAL_SEC = 600;
const WATCHER_INTERVAL_FLOOR_SEC = 60;
const WATCHER_INTERVAL_TEST_FLOOR_SEC = 5;
const WATCHER_INTERVAL_CEIL_SEC = 86_400;
const WATCHERS_NAME_MAX = 120;
const WATCHERS_URL_MAX = 2048;
const WATCHERS_JSON_PATH_MAX = 200;
const WATCHERS_INSTRUCTION_MAX = 2000;
const WATCHERS_TARGET_BOT_ID_MAX = 64;
const WATCHERS_PREVIEW_MAX = 200;
const WATCHERS_FETCH_TIMEOUT_MS = 10_000;
const WATCHERS_MAX_REDIRECTS = 4;
const WATCHERS_MAX_BODY_BYTES = 1_048_576;
const WATCHERS_TICK_DEFAULT_MS = 30_000;
const WATCHERS_ALLOW_PRIVATE_ENV = "CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP";
const WATCHERS_TICK_ENV = "CLAUDE_PEERS_WATCHERS_TICK_MS";

const WATCHERS_FETCH_HEADERS = {
  "User-Agent": "peers-bridge-watchers/1.0",
  "Accept": "application/json, application/rss+xml, application/atom+xml, application/xml, text/html;q=0.9, */*;q=0.8",
  "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
};

/** Extraction failures are check failures (never a fingerprint change). */
class WatcherExtractionError extends Error {}

export function createWatchersModule(deps: WatchersDeps) {
  const { db, hubToken, validToken, verifyCloudflareAccess, isHubAuthenticated, normalizeRoomId, broadcast, onWatcherTriggered } = deps;

  // --- Schema (idempotent) ---
  // `hub_id` keeps the table multi-tenant ready (architecture gate): the
  // column defaults to 'default' and the index covers the tenant-scoped scan.
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_watchers (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      name TEXT NOT NULL,
      url TEXT NOT NULL,
      kind TEXT NOT NULL DEFAULT 'http_hash',
      json_path TEXT NOT NULL DEFAULT '',
      interval_sec INTEGER NOT NULL DEFAULT 600,
      enabled INTEGER NOT NULL DEFAULT 1,
      room_id TEXT NOT NULL DEFAULT 'direct:hubbot',
      target_bot_id TEXT NOT NULL DEFAULT 'hubbot',
      instruction TEXT NOT NULL DEFAULT '',
      last_fingerprint TEXT NOT NULL DEFAULT '',
      last_preview TEXT NOT NULL DEFAULT '',
      last_status INTEGER,
      last_error TEXT NOT NULL DEFAULT '',
      last_checked_at TEXT,
      last_triggered_at TEXT,
      trigger_count INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_watchers_hub_enabled ON hubbot_watchers(hub_id, enabled, id)");

  // --- Shared helpers ---

  function watcherRow(id: number): WatcherRow | null {
    return (db.query("SELECT * FROM hubbot_watchers WHERE id = ?").get(id) as WatcherRow | undefined) ?? null;
  }

  function watcherToPublic(row: WatcherRow): Record<string, unknown> {
    return {
      id: row.id,
      hub_id: row.hub_id,
      name: row.name,
      url: row.url,
      kind: row.kind,
      json_path: row.json_path,
      interval_sec: row.interval_sec,
      enabled: row.enabled === 1,
      room_id: row.room_id,
      target_bot_id: row.target_bot_id,
      instruction: row.instruction,
      last_fingerprint: row.last_fingerprint,
      last_preview: row.last_preview,
      last_status: row.last_status ?? null,
      last_error: row.last_error,
      last_checked_at: row.last_checked_at ?? null,
      last_triggered_at: row.last_triggered_at ?? null,
      trigger_count: row.trigger_count,
      created_at: row.created_at,
      updated_at: row.updated_at,
    };
  }

  function watcherJsonResponse(body: unknown, init?: ResponseInit): Response {
    const response = Response.json(body, init);
    response.headers.set("Cache-Control", "no-store");
    return response;
  }

  function bearerTokenFromWatcherRequest(req: Request): string {
    const auth = req.headers.get("Authorization") ?? "";
    return auth.startsWith("Bearer ") ? auth.slice(7) : "";
  }

  async function hasWatchersManagementAuth(req: Request): Promise<boolean> {
    return isHubAuthenticated(req)
      || (hubToken.length > 0 && validToken(bearerTokenFromWatcherRequest(req)))
      || Boolean(await verifyCloudflareAccess(req));
  }

  function broadcastWatchersUpdated(payload: Record<string, unknown>): void {
    broadcast(WATCHERS_SSE_EVENT, payload);
  }

  function watchersAllowPrivateHttp(): boolean {
    return process.env[WATCHERS_ALLOW_PRIVATE_ENV] === "1";
  }

  /**
   * Test environment detection: the loopback-private-http allowance exists
   * purely for offline tests, so it doubles as the signal that relaxes the
   * interval floor (5s instead of 60s) for fast test cycles.
   */
  function isWatchersTestEnv(): boolean {
    return watchersAllowPrivateHttp() || process.env.NODE_ENV === "test";
  }

  function watcherIdParam(raw: string): number {
    const id = Number(raw);
    if (!Number.isInteger(id) || id <= 0) throw new RequestValidationError("watcher id must be a positive integer");
    return id;
  }

  function clipWatcherText(value: string, maxLen: number): string {
    return Array.from(value).slice(0, maxLen).join("");
  }

  function sanitizeWatcherSingleLine(value: unknown, field: string, maxLen: number, required: boolean): string {
    if (value === undefined || value === null) {
      if (required) throw new RequestValidationError(`${field} is required`);
      return "";
    }
    if (typeof value !== "string") throw new RequestValidationError(`${field} must be a string`);
    const cleaned = value.replace(/[\x00-\x1f\x7f]/g, " ").replace(/\s+/g, " ").trim();
    if (required && !cleaned) throw new RequestValidationError(`${field} is required`);
    if (cleaned.length > maxLen) throw new RequestValidationError(`${field} must be at most ${maxLen} characters`);
    return cleaned;
  }

  function requiredWatcherName(raw: unknown): string {
    return sanitizeWatcherSingleLine(raw, "name", WATCHERS_NAME_MAX, true);
  }

  function optionalWatcherJsonPath(raw: unknown): string {
    if (raw === undefined || raw === null || raw === "") return "";
    if (typeof raw !== "string") throw new RequestValidationError("json_path must be a string");
    const cleaned = raw.trim();
    if (!cleaned) return "";
    if (cleaned.length > WATCHERS_JSON_PATH_MAX) {
      throw new RequestValidationError(`json_path must be at most ${WATCHERS_JSON_PATH_MAX} characters`);
    }
    if (!/^[A-Za-z0-9_.-]+$/.test(cleaned)) {
      throw new RequestValidationError("json_path may only contain letters, digits, dots, underscores and dashes");
    }
    return cleaned;
  }

  function optionalWatcherInstruction(raw: unknown): string {
    if (raw === undefined || raw === null) return "";
    if (typeof raw !== "string") throw new RequestValidationError("instruction must be a string");
    const cleaned = raw
      .replace(/\r\n?/g, "\n")
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, " ")
      .trim();
    if (cleaned.length > WATCHERS_INSTRUCTION_MAX) {
      throw new RequestValidationError(`instruction must be at most ${WATCHERS_INSTRUCTION_MAX} characters`);
    }
    return cleaned;
  }

  function normalizeWatcherKind(raw: unknown): string {
    if (raw === undefined || raw === null || raw === "") return "http_hash";
    if (typeof raw !== "string") throw new RequestValidationError("kind must be a string");
    const value = raw.trim().toLowerCase();
    if (!WATCHER_KINDS.has(value)) {
      throw new RequestValidationError(`kind must be one of: ${Array.from(WATCHER_KINDS).join(", ")}`);
    }
    return value;
  }

  function clampWatcherIntervalSec(raw: unknown): number {
    if (raw === undefined || raw === null || raw === "") return WATCHERS_DEFAULT_INTERVAL_SEC;
    const parsed = typeof raw === "number" ? raw : Number(String(raw).trim());
    if (!Number.isFinite(parsed)) throw new RequestValidationError("interval_sec must be a finite number");
    const floor = isWatchersTestEnv() ? WATCHER_INTERVAL_TEST_FLOOR_SEC : WATCHER_INTERVAL_FLOOR_SEC;
    return Math.min(WATCHER_INTERVAL_CEIL_SEC, Math.max(floor, Math.round(parsed)));
  }

  function normalizeWatcherEnabled(raw: unknown): number {
    if (raw === undefined || raw === null) return 1;
    if (raw === true || raw === 1 || raw === "1" || raw === "true") return 1;
    if (raw === false || raw === 0 || raw === "0" || raw === "false") return 0;
    throw new RequestValidationError("enabled must be a boolean");
  }

  function normalizeWatcherRoomId(raw: unknown): string {
    if (raw === undefined || raw === null || raw === "") return WATCHERS_DEFAULT_ROOM_ID;
    const normalized = normalizeRoomId(raw);
    return normalized ?? WATCHERS_DEFAULT_ROOM_ID;
  }

  function normalizeWatcherTargetBotId(raw: unknown): string {
    if (raw === undefined || raw === null || raw === "") return WATCHERS_DEFAULT_TARGET_BOT_ID;
    if (typeof raw !== "string") throw new RequestValidationError("target_bot_id must be a string");
    const cleaned = raw.trim();
    if (!cleaned) return WATCHERS_DEFAULT_TARGET_BOT_ID;
    if (cleaned.length > WATCHERS_TARGET_BOT_ID_MAX) {
      throw new RequestValidationError(`target_bot_id must be at most ${WATCHERS_TARGET_BOT_ID_MAX} characters`);
    }
    if (/[\x00-\x1f\x7f]/.test(cleaned)) {
      throw new RequestValidationError("target_bot_id must be printable characters");
    }
    return cleaned;
  }

  /**
   * SSRF gate for watcher targets. The default path reuses the shared
   * `assertPublicHttpUrl` contract (scheme + credential + private-IP and
   * private-host blocking, DNS resolution included). The explicit test-mode
   * escape (`CLAUDE_PEERS_WATCHERS_ALLOW_PRIVATE_HTTP=1`) skips only the
   * private-address blocking so offline loopback stubs stay reachable while
   * scheme and credential rules still apply.
   */
  async function ssrfCheckedWatcherUrl(raw: string): Promise<URL> {
    if (watchersAllowPrivateHttp()) {
      let parsed: URL;
      try {
        parsed = new URL(raw);
      } catch {
        throw new RequestValidationError("Invalid URL");
      }
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        throw new RequestValidationError("Only http and https URLs are allowed");
      }
      if (parsed.username || parsed.password) {
        throw new RequestValidationError("Credentials in URL are not allowed");
      }
      return parsed;
    }
    return assertPublicHttpUrl(raw);
  }

  async function validatedWatcherUrl(raw: unknown): Promise<string> {
    if (typeof raw !== "string" || !raw.trim()) throw new RequestValidationError("url is required");
    const trimmed = raw.trim();
    if (trimmed.length > WATCHERS_URL_MAX) {
      throw new RequestValidationError(`url must be at most ${WATCHERS_URL_MAX} characters`);
    }
    return (await ssrfCheckedWatcherUrl(trimmed)).toString();
  }

  // --- Value extraction ---

  function resolveJsonDotPath(root: unknown, path: string): unknown {
    if (!path) return root;
    let current: unknown = root;
    for (const segment of path.split(".")) {
      if (current === null || current === undefined) return undefined;
      if (Array.isArray(current)) {
        const index = Number(segment);
        if (!Number.isInteger(index) || index < 0 || index >= current.length) return undefined;
        current = current[index];
      } else if (typeof current === "object") {
        const record = current as Record<string, unknown>;
        if (!Object.prototype.hasOwnProperty.call(record, segment)) return undefined;
        current = record[segment];
      } else {
        return undefined;
      }
    }
    return current;
  }

  function stableWatcherJsonText(value: unknown): string {
    if (typeof value === "string") return value;
    const encoded = JSON.stringify(value);
    return typeof encoded === "string" ? encoded : "";
  }

  function clipWatcherPreview(value: string): string {
    const flat = value.replace(/\s+/g, " ").trim();
    return clipWatcherText(flat, WATCHERS_PREVIEW_MAX);
  }

  /** Line-level normalization so cosmetic whitespace never triggers a wakeup. */
  function normalizeWatcherBodyText(text: string): string {
    return text
      .replace(/\r\n?/g, "\n")
      .replace(/[ \t]+$/gm, "")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function decodeWatcherXmlText(input: string): string {
    return input
      .replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos);/g, (_match, entity: string) => {
        if (entity === "amp") return "&";
        if (entity === "lt") return "<";
        if (entity === "gt") return ">";
        if (entity === "quot") return '"';
        if (entity === "apos") return "'";
        if (entity.startsWith("#x") || entity.startsWith("#X")) {
          const cp = parseInt(entity.slice(2), 16);
          return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
        }
        if (entity.startsWith("#")) {
          const cp = parseInt(entity.slice(1), 10);
          return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
        }
        return "";
      })
      .replace(/\s+/g, " ")
      .trim();
  }

  function firstXmlElementText(xml: string, tags: string[]): string | null {
    for (const tag of tags) {
      const match = new RegExp(`<${tag}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${tag}>`, "i").exec(xml);
      if (!match) continue;
      let inner = match[1];
      if (/^<!\[CDATA\[([\s\S]*)\]\]>$/.test(inner.trim())) {
        inner = inner.trim().replace(/^<!\[CDATA\[/, "").replace(/\]\]>$/, "");
      }
      const decoded = decodeWatcherXmlText(inner);
      if (decoded) return decoded;
    }
    return null;
  }

  /** First RSS `<item>` or Atom `<entry>` id + title (regex based, no deps). */
  function parseFirstFeedEntry(xml: string): { id: string; title: string } | null {
    const entryMatch = /<(?:entry|item)(?:\s[^>]*)?>([\s\S]*?)<\/(?:entry|item)>/i.exec(xml);
    if (!entryMatch) return null;
    const entry = entryMatch[1];
    const id = firstXmlElementText(entry, ["guid", "id"]) ?? "";
    const title = firstXmlElementText(entry, ["title"]) ?? "";
    if (!id && !title) return null;
    return { id, title };
  }

  function firstGithubArrayElement(bodyText: string, what: string): Record<string, unknown> {
    let parsed: unknown;
    try {
      parsed = JSON.parse(bodyText);
    } catch {
      throw new WatcherExtractionError(`invalid JSON body for ${what}`);
    }
    if (!Array.isArray(parsed) || parsed.length === 0) {
      throw new WatcherExtractionError(`no ${what} found`);
    }
    const first = parsed[0];
    if (!first || typeof first !== "object" || Array.isArray(first)) {
      throw new WatcherExtractionError(`first ${what} entry is not an object`);
    }
    return first as Record<string, unknown>;
  }

  function extractWatcherValue(kind: string, jsonPath: string, bodyText: string): { value: string; preview: string } {
    switch (kind) {
      case "http_hash": {
        const normalized = normalizeWatcherBodyText(bodyText);
        if (!normalized) throw new WatcherExtractionError("empty response body");
        return { value: normalized, preview: clipWatcherPreview(normalized) };
      }
      case "http_json": {
        let parsed: unknown;
        try {
          parsed = JSON.parse(bodyText);
        } catch {
          throw new WatcherExtractionError("invalid JSON body");
        }
        const selected = resolveJsonDotPath(parsed, jsonPath);
        if (selected === undefined) {
          throw new WatcherExtractionError(jsonPath ? `json_path "${jsonPath}" not found` : "empty JSON value");
        }
        const value = stableWatcherJsonText(selected);
        if (!value) throw new WatcherExtractionError("empty JSON value");
        return { value, preview: clipWatcherPreview(value) };
      }
      case "rss_atom": {
        const entry = parseFirstFeedEntry(bodyText);
        if (!entry) throw new WatcherExtractionError("no feed entry found");
        const value = `${entry.id}\n${entry.title}`;
        const preview = entry.title && entry.id ? `${entry.title} · ${entry.id}` : (entry.title || entry.id);
        return { value, preview: clipWatcherPreview(preview) };
      }
      case "github_releases": {
        const release = firstGithubArrayElement(bodyText, "releases");
        const tag = typeof release.tag_name === "string" ? release.tag_name.trim() : "";
        if (!tag) throw new WatcherExtractionError("latest release has no tag_name");
        const name = typeof release.name === "string" && release.name.trim() ? release.name.trim() : "";
        return { value: tag, preview: clipWatcherPreview(name ? `${tag} · ${name}` : tag) };
      }
      case "github_issues": {
        const issue = firstGithubArrayElement(bodyText, "issues");
        const id = typeof issue.id === "number" ? String(issue.id) : (typeof issue.id === "string" ? issue.id.trim() : "");
        const title = typeof issue.title === "string" ? issue.title.trim() : "";
        if (!id && !title) throw new WatcherExtractionError("latest issue has no id or title");
        return { value: `${id}\n${title}`, preview: clipWatcherPreview(`#${id} ${title}`.trim()) };
      }
      default:
        throw new WatcherExtractionError(`unsupported watcher kind: ${kind}`);
    }
  }

  // --- Zero-token fetch + fingerprint check ---

  type WatcherFetchOutcome = { status: number; contentType: string; bodyText: string };

  /**
   * SSRF-checked GET with manual redirect following: every redirect hop is
   * re-validated through the same public-URL assertion so a public URL can
   * never bounce the fetch into a private network. Bodies are capped at 1 MiB.
   */
  async function fetchWatcherResponse(rawUrl: string): Promise<WatcherFetchOutcome> {
    let current = await ssrfCheckedWatcherUrl(rawUrl);
    let response: Response | null = null;
    for (let hop = 0; hop <= WATCHERS_MAX_REDIRECTS; hop++) {
      response = await fetch(current.toString(), {
        method: "GET",
        redirect: "manual",
        signal: AbortSignal.timeout(WATCHERS_FETCH_TIMEOUT_MS),
        headers: WATCHERS_FETCH_HEADERS,
      });
      const isRedirect = response.status >= 300 && response.status < 400;
      const location = response.headers.get("location");
      if (!isRedirect || !location) break;
      if (hop === WATCHERS_MAX_REDIRECTS) break;
      current = await ssrfCheckedWatcherUrl(new URL(location, current).toString());
    }
    if (!response) throw new WatcherExtractionError("no response");
    const contentType = (response.headers.get("content-type") ?? "").toLowerCase();
    const reader = response.body?.getReader();
    if (!reader) return { status: response.status, contentType, bodyText: "" };
    const decoder = new TextDecoder("utf-8", { fatal: false });
    let total = 0;
    let bodyText = "";
    while (total < WATCHERS_MAX_BODY_BYTES) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value) {
        total += value.byteLength;
        bodyText += decoder.decode(value, { stream: true });
      }
    }
    try {
      await reader.cancel();
    } catch {
      /* Best effort: the capped prefix is already decoded. */
    }
    bodyText += decoder.decode();
    return { status: response.status, contentType, bodyText };
  }

  function recordWatcherCheckFailure(id: number, status: number, message: string, now: string): void {
    try {
      db.run("UPDATE hubbot_watchers SET last_status = ?, last_error = ?, last_checked_at = ? WHERE id = ?", [
        status,
        clipWatcherText(message, 300),
        now,
        id,
      ]);
    } catch {
      /* Bookkeeping failures must never break the check loop. */
    }
  }

  /**
   * One zero-token check. First run records the baseline; an unchanged
   * fingerprint only refreshes bookkeeping (zero LLM calls, zero wakeups);
   * a changed fingerprint bumps the trigger fields in one SQLite
   * transaction, emits `hubbot_watchers_updated`, and wakes HubBot through
   * `onWatcherTriggered` with the factual delta. Fetch or extraction
   * failures (including non-2xx responses) are recorded on the row and
   * never masquerade as a change.
   */
  async function checkWatcherOnce(id: number): Promise<WatcherCheckResult> {
    const row = watcherRow(id);
    if (!row) {
      return { ok: false, checked: false, changed: false, triggered: false, fingerprint: "", preview: "", error: "watcher_not_found" };
    }
    const now = new Date().toISOString();
    let status = 0;
    try {
      const fetchOutcome = await fetchWatcherResponse(row.url);
      status = fetchOutcome.status;
      if (fetchOutcome.status < 200 || fetchOutcome.status >= 300) {
        const message = `http_${fetchOutcome.status}`;
        recordWatcherCheckFailure(id, status, message, now);
        return {
          ok: false,
          checked: false,
          changed: false,
          triggered: false,
          fingerprint: row.last_fingerprint,
          preview: row.last_preview,
          error: message,
        };
      }
      const extracted = extractWatcherValue(row.kind, row.json_path, fetchOutcome.bodyText);
      const fingerprint = createHash("sha256").update(extracted.value, "utf8").digest("hex");
      const preview = extracted.preview;
      const firstRun = row.last_fingerprint === "";
      const changed = !firstRun && fingerprint !== row.last_fingerprint;
      if (!changed) {
        db.run(
          "UPDATE hubbot_watchers SET last_fingerprint = ?, last_preview = ?, last_status = ?, last_error = '', last_checked_at = ? WHERE id = ?",
          [fingerprint, preview, status, now, id],
        );
        return { ok: true, checked: true, changed: false, triggered: false, fingerprint, preview };
      }
      db.transaction(() => {
        db.run(
          `UPDATE hubbot_watchers SET
             last_fingerprint = ?, last_preview = ?, last_status = ?, last_error = '',
             last_checked_at = ?, last_triggered_at = ?, trigger_count = trigger_count + 1
           WHERE id = ?`,
          [fingerprint, preview, status, now, now, id],
        );
      })();
      const fresh = watcherRow(id) ?? row;
      broadcastWatchersUpdated({ action: "triggered", watcher: watcherToPublic(fresh) });
      onWatcherTriggered(fresh, row.last_preview, preview);
      return { ok: true, checked: true, changed: true, triggered: true, fingerprint, preview };
    } catch (error) {
      const message = error instanceof RequestValidationError
        ? error.message
        : (error instanceof Error ? error.message : String(error));
      recordWatcherCheckFailure(id, status, message, now);
      return {
        ok: false,
        checked: false,
        changed: false,
        triggered: false,
        fingerprint: row.last_fingerprint,
        preview: row.last_preview,
        error: clipWatcherText(message, 300),
      };
    }
  }

  // --- HTTP handlers (all require hub auth; 401 when unauthenticated) ---

  async function readWatcherJsonObject(req: Request): Promise<Record<string, unknown>> {
    const raw = await req.text().catch(() => "");
    if (!raw.trim()) throw new RequestValidationError("Expected a JSON object");
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch {
      throw new RequestValidationError("Expected a JSON object");
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new RequestValidationError("Expected a JSON object");
    }
    return parsed as Record<string, unknown>;
  }

  async function readOptionalWatcherJsonObject(req: Request): Promise<Record<string, unknown>> {
    const raw = await req.text().catch(() => "");
    if (!raw.trim()) return {};
    try {
      const parsed = JSON.parse(raw) as unknown;
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
      return parsed as Record<string, unknown>;
    } catch {
      return {};
    }
  }

  function handleListWatchers(url: URL): Response {
    const enabledFilter = (url.searchParams.get("enabled") ?? "").trim().toLowerCase();
    let rows: WatcherRow[];
    if (enabledFilter === "0" || enabledFilter === "false") {
      rows = db.query("SELECT * FROM hubbot_watchers WHERE enabled = 0 ORDER BY id ASC").all() as WatcherRow[];
    } else if (enabledFilter === "1" || enabledFilter === "true") {
      rows = db.query("SELECT * FROM hubbot_watchers WHERE enabled = 1 ORDER BY id ASC").all() as WatcherRow[];
    } else {
      if (enabledFilter) throw new RequestValidationError("enabled must be 0 or 1");
      rows = db.query("SELECT * FROM hubbot_watchers ORDER BY id ASC").all() as WatcherRow[];
    }
    const watchers = rows.map(watcherToPublic);
    return watcherJsonResponse({ ok: true, watchers, count: watchers.length });
  }

  async function handleCreateWatcher(req: Request): Promise<Response> {
    const body = await readWatcherJsonObject(req);
    const name = requiredWatcherName(body.name);
    const url = await validatedWatcherUrl(body.url);
    const kind = normalizeWatcherKind(body.kind);
    const jsonPath = optionalWatcherJsonPath(body.json_path);
    const intervalSec = clampWatcherIntervalSec(body.interval_sec);
    const enabled = normalizeWatcherEnabled(body.enabled);
    const roomId = normalizeWatcherRoomId(body.room_id);
    const targetBotId = normalizeWatcherTargetBotId(body.target_bot_id);
    const instruction = optionalWatcherInstruction(body.instruction);
    const now = new Date().toISOString();
    const inserted = db.run(
      `INSERT INTO hubbot_watchers
         (hub_id, name, url, kind, json_path, interval_sec, enabled, room_id, target_bot_id, instruction, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      ["default", name, url, kind, jsonPath, intervalSec, enabled, roomId, targetBotId, instruction, now, now],
    );
    const id = Number(inserted.lastInsertRowid);
    const row = watcherRow(id);
    if (!row) throw new Error("failed to create watcher");
    broadcastWatchersUpdated({ action: "created", watcher: watcherToPublic(row) });
    return watcherJsonResponse({ ok: true, watcher: watcherToPublic(row) }, { status: 201 });
  }

  async function handlePatchWatcher(req: Request, rawId: string): Promise<Response> {
    const id = watcherIdParam(rawId);
    const body = await readWatcherJsonObject(req);
    const current = watcherRow(id);
    if (!current) return watcherJsonResponse({ ok: false, error: "not_found" }, { status: 404 });
    const fields: string[] = [];
    const values: (string | number)[] = [];
    if ("name" in body) {
      fields.push("name = ?");
      values.push(requiredWatcherName(body.name));
    }
    if ("url" in body) {
      fields.push("url = ?");
      values.push(await validatedWatcherUrl(body.url));
    }
    if ("kind" in body) {
      fields.push("kind = ?");
      values.push(normalizeWatcherKind(body.kind));
    }
    if ("json_path" in body) {
      fields.push("json_path = ?");
      values.push(optionalWatcherJsonPath(body.json_path));
    }
    if ("interval_sec" in body) {
      fields.push("interval_sec = ?");
      values.push(clampWatcherIntervalSec(body.interval_sec));
    }
    if ("enabled" in body) {
      fields.push("enabled = ?");
      values.push(normalizeWatcherEnabled(body.enabled));
    }
    if ("room_id" in body) {
      fields.push("room_id = ?");
      values.push(normalizeWatcherRoomId(body.room_id));
    }
    if ("target_bot_id" in body) {
      fields.push("target_bot_id = ?");
      values.push(normalizeWatcherTargetBotId(body.target_bot_id));
    }
    if ("instruction" in body) {
      fields.push("instruction = ?");
      values.push(optionalWatcherInstruction(body.instruction));
    }
    // Re-targeting a watcher (new URL, kind, or json_path) moves it into a
    // different fingerprint space, so the baseline is re-established instead
    // of firing a spurious change trigger against the old fingerprint.
    if ("url" in body || "kind" in body || "json_path" in body) {
      fields.push("last_fingerprint = ''");
      fields.push("last_preview = ''");
    }
    if (fields.length) {
      fields.push("updated_at = ?");
      values.push(new Date().toISOString(), id);
      db.run(`UPDATE hubbot_watchers SET ${fields.join(", ")} WHERE id = ?`, values);
    }
    const row = watcherRow(id);
    if (!row) return watcherJsonResponse({ ok: false, error: "not_found" }, { status: 404 });
    broadcastWatchersUpdated({ action: "updated", watcher: watcherToPublic(row) });
    return watcherJsonResponse({ ok: true, watcher: watcherToPublic(row) });
  }

  function handleDeleteWatcher(rawId: string): Response {
    const id = watcherIdParam(rawId);
    const current = watcherRow(id);
    if (!current) return watcherJsonResponse({ ok: false, error: "not_found" }, { status: 404 });
    db.run("DELETE FROM hubbot_watchers WHERE id = ?", [id]);
    broadcastWatchersUpdated({ action: "deleted", id, watcher: watcherToPublic(current) });
    return watcherJsonResponse({ ok: true, deleted_id: id });
  }

  async function handleCheckWatcher(req: Request, rawId: string): Promise<Response> {
    const id = watcherIdParam(rawId);
    await readOptionalWatcherJsonObject(req);
    const result = await checkWatcherOnce(id);
    if (result.error === "watcher_not_found") {
      return watcherJsonResponse({ ok: false, error: "not_found" }, { status: 404 });
    }
    return watcherJsonResponse(result);
  }

  /** Route dispatcher for `/api/hubbot/watchers*` (sub path starts at `/watchers`). */
  async function handleWatchersRoute(req: Request, url: URL, sub: string, method: string): Promise<Response> {
    if (!(await hasWatchersManagementAuth(req))) {
      return watcherJsonResponse({ ok: false, error: "unauthorized" }, { status: 401 });
    }
    if (method === "GET" && sub === "/watchers") return handleListWatchers(url);
    if (method === "POST" && sub === "/watchers") return await handleCreateWatcher(req);
    const itemRoute = /^\/watchers\/(\d+)$/.exec(sub);
    if (itemRoute && method === "PATCH") return await handlePatchWatcher(req, itemRoute[1]);
    if (itemRoute && method === "DELETE") return handleDeleteWatcher(itemRoute[1]);
    const checkRoute = /^\/watchers\/(\d+)\/check$/.exec(sub);
    if (checkRoute && method === "POST") return await handleCheckWatcher(req, checkRoute[1]);
    return watcherJsonResponse({ ok: false, error: "not_found" }, { status: 404 });
  }

  // --- Background tick ---

  function parseWatchersTickMs(): number {
    const raw = process.env[WATCHERS_TICK_ENV];
    if (raw === undefined || raw.trim() === "") return WATCHERS_TICK_DEFAULT_MS;
    const value = Number(raw.trim());
    return Number.isFinite(value) && value >= 0 ? value : WATCHERS_TICK_DEFAULT_MS;
  }

  const watchersTickMs = parseWatchersTickMs();
  let watchersTickTimer: ReturnType<typeof setInterval> | null = null;
  const inFlightWatcherChecks = new Set<number>();

  function dueWatcherIds(nowMs: number): number[] {
    const rows = db
      .query("SELECT id, last_checked_at, interval_sec FROM hubbot_watchers WHERE enabled = 1")
      .all() as Array<{ id: number; last_checked_at: string | null; interval_sec: number }>;
    const out: number[] = [];
    for (const row of rows) {
      if (!row.last_checked_at) {
        out.push(Number(row.id));
        continue;
      }
      const checkedAt = Date.parse(row.last_checked_at);
      if (!Number.isFinite(checkedAt)) {
        out.push(Number(row.id));
        continue;
      }
      const elapsedSec = (nowMs - checkedAt) / 1000;
      const intervalSec = Number(row.interval_sec);
      if (!Number.isFinite(intervalSec) || intervalSec < 1 || elapsedSec >= intervalSec - 0.5) {
        out.push(Number(row.id));
      }
    }
    return out;
  }

  /**
   * One lightweight 30s tick: find due enabled watchers and fire each as an
   * independent background check. Per-watcher in-flight tracking (plus the
   * 10s fetch timeout) guarantees overlapping ticks never double-check the
   * same watcher. Tick failures never break the broker.
   */
  function runWatchersTick(): void {
    let due: number[] = [];
    try {
      due = dueWatcherIds(Date.now());
    } catch {
      return;
    }
    for (const id of due) {
      if (inFlightWatcherChecks.has(id)) continue;
      inFlightWatcherChecks.add(id);
      void checkWatcherOnce(id)
        .catch(() => {
          /* Background check failures are recorded on the row, not thrown. */
        })
        .finally(() => {
          inFlightWatcherChecks.delete(id);
        });
    }
  }

  function start(): void {
    if (watchersTickTimer !== null || watchersTickMs <= 0) return;
    watchersTickTimer = setInterval(() => {
      try {
        runWatchersTick();
      } catch {
        /* Fail-quiet: the tick must never break the broker. */
      }
    }, watchersTickMs);
    watchersTickTimer.unref?.();
  }

  function stop(): void {
    if (watchersTickTimer !== null) {
      clearInterval(watchersTickTimer);
      watchersTickTimer = null;
    }
  }

  return {
    checkWatcherOnce,
    handleWatchersRoute,
    start,
    stop,
  };
}
