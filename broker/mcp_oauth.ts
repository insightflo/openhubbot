// OAuth 2.1 authorization server for the hub `/mcp` endpoint.
//
// Implements the remote MCP connector flow used by Claude / ChatGPT custom
// connectors: RFC 9728 protected-resource metadata, RFC 8414 authorization
// server metadata, RFC 7591 dynamic client registration, authorization code +
// PKCE (S256 only) and rotating refresh tokens.
//
// Security invariants:
// - HUB_TOKEN is never stored, logged or embedded in URLs/redirects. It is
//   compared with timingSafeEqual and only a HMAC fingerprint is persisted.
// - Access/refresh tokens and authorization codes are random (>=32 bytes) and
//   stored as SHA-256 hashes only.
// - OAuth access tokens are scoped to `aud = <canonical origin>/mcp` and are
//   only honored by `/mcp` (never `/api/*` or any other route).
// - The peer bound at approval is immutable: codes and tokens carry `peer_id`
//   verbatim, `/mcp` looks it up by id only (never re-resolving, never
//   auto-creating), and deleting the peer revokes its whole OAuth footprint.
//   Legacy pre-`peer_id` rows fail closed everywhere (revoked by the migration,
//   rejected by access/refresh/code validation): an alias alone can never
//   re-prove the originally approved peer, so those connectors re-approve.
// - Every token family has an absolute `family_expires_at` ceiling (default
//   90d): refresh rotation preserves it and clamps both token expiries to it.
// - Operator session listing and family/peer revocation never expose raw
//   tokens or token hashes.
// - Client redirect URIs are matched exactly against the registered list.
//   RFC 8252 section 7.3 would allow ignoring loopback ports, but exact match
//   is deliberately used here (Claude Code re-registers per run).
// - All state-mutating rows are consumed with conditional UPDATEs inside
//   SQLite transactions so codes are single-use and refresh rotation is atomic.

import type { Database } from "bun:sqlite";
import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

const ACCESS_TOKEN_TTL_MS = 60 * 60 * 1000;
const REFRESH_TOKEN_TTL_MS = 30 * 24 * 60 * 60 * 1000;
// Absolute ceiling on a token family's total lifetime: sliding refresh can
// never extend past `family_expires_at`, which is fixed at the first code
// exchange. Default 90 days; `McpOAuthOptions.familyMaxTtlMs` overrides it for
// deterministic tests.
export const FAMILY_MAX_TTL_MS = 90 * 24 * 60 * 60 * 1000;
const AUTH_CODE_TTL_MS = 60 * 1000;
const AUTHORIZE_REQUEST_TTL_MS = 10 * 60 * 1000;
const MAX_CLIENTS = 200;
const STALE_CLIENT_MS = 30 * 24 * 60 * 60 * 1000;
const EVICT_UNREDEEMED_CLIENT_AFTER_MS = 24 * 60 * 60 * 1000;
const RATE_LIMIT_WINDOW_MS = 60 * 1000;
const RATE_LIMIT_MAX = 10;
const LOGIN_FAILURE_THRESHOLD = 5;
const LOGIN_BACKOFF_BASE_MS = 1000;
const LOGIN_BACKOFF_CAP_MS = 60 * 1000;

const PROTECTED_RESOURCE_PATHS = new Set([
  "/.well-known/oauth-protected-resource",
  "/.well-known/oauth-protected-resource/mcp",
]);
const AUTH_SERVER_META_PATHS = new Set([
  "/.well-known/oauth-authorization-server",
  "/.well-known/openid-configuration",
]);
const CORS_PATHS = new Set([
  "/.well-known/oauth-protected-resource",
  "/.well-known/oauth-protected-resource/mcp",
  "/.well-known/oauth-authorization-server",
  "/.well-known/openid-configuration",
  "/register",
  "/oauth/token",
  "/oauth/revoke",
]);
const PUBLIC_PATHS = new Set([
  ...PROTECTED_RESOURCE_PATHS,
  ...AUTH_SERVER_META_PATHS,
  "/register",
  "/oauth/authorize",
  "/oauth/token",
  "/oauth/revoke",
]);

export function isMcpOAuthPath(rawPath: string): boolean {
  return PUBLIC_PATHS.has(rawPath);
}

export interface McpOAuthClientRow {
  client_id: string;
  client_secret_hash: string | null;
  client_name: string;
  redirect_uris_json: string;
  token_endpoint_auth_method: string;
  hub_id: string;
  created_at: number;
  last_token_at: number | null;
}

export interface McpOAuthTokenRow {
  token_hash: string;
  kind: string;
  family_id: string;
  client_id: string;
  resource: string;
  scope: string;
  alias: string;
  /** Immutable peer binding (G2): resolved once at approval, never re-resolved. */
  peer_id: string | null;
  token_fingerprint: string;
  hub_id: string;
  created_at: number;
  expires_at: number;
  /** Absolute family ceiling; preserved across every refresh rotation. */
  family_expires_at: number | null;
  used_at: number | null;
  revoked_at: number | null;
}

export interface McpOAuthAccessInfo {
  client_id: string;
  family_id: string;
  /** Bound peer id. Null only for legacy rows, which every validator rejects. */
  peer_id: string | null;
  alias: string;
  resource: string;
  scope: string;
}

/** Operator-facing OAuth family summary. Never contains raw tokens or hashes. */
export interface McpOAuthSessionSummary {
  family_id: string;
  client_id: string;
  client_name: string | null;
  peer_id: string | null;
  alias: string;
  scope: string;
  created_at: number;
  expires_at: number;
  family_expires_at: number | null;
  revoked_at: number | null;
  active_access_count: number;
  active_refresh_count: number;
}

export interface McpOAuthOptions {
  db: Database;
  hubToken: string;
  hubId?: string;
  now?: () => number;
  /** Trusted-proxy-aware remote address (loopback + tunnel aware). */
  getRemoteAddr?: (req: Request) => string;
  /** Existing broker origin resolver (`reportHtmlViewOrigin`). */
  fallbackOrigin?: (req: Request, url: URL) => string;
  enabled?: boolean;
  /** Absolute family lifetime ceiling override (default 90 days; tests only). */
  familyMaxTtlMs?: number;
  /**
   * Resolve (creating if needed) the non-privileged peer bound to an approved
   * OAuth alias. Called exactly once per approval; the returned id is stored
   * immutably on the code and every token it mints. Returning null fails the
   * approval closed (no code is issued).
   */
  resolvePeerForBinding?: (alias: string) => string | null;
  /**
   * True when the request carries an operator credential (api-scoped dashboard
   * session cookie or a verified Cloudflare Access JWT). Such callers may
   * approve `/oauth/authorize` in one click without the raw hub token.
   */
  isAuthorizedOperator?: (req: Request) => boolean | Promise<boolean>;
}

export interface McpOAuthModule {
  enabled: boolean;
  handlePublicRoute(req: Request, rawPath: string, method: string, url: URL): Promise<Response> | Response | null;
  canonicalOrigin(req: Request, url: URL): string;
  canonicalResource(req: Request, url: URL): string;
  resourceMetadataUrl(req: Request, url: URL): string;
  wwwAuthenticate(req: Request, url: URL): string;
  bearerToken(req: Request): string;
  validAccessToken(token: string, expectedResource: string, atMs?: number): McpOAuthAccessInfo | null;
  accessInfoForRequest(req: Request, url: URL): McpOAuthAccessInfo | null;
  cleanup(nowMs?: number): void;
  startCleanup(intervalMs?: number): () => void;
  /** Operator-only: active/recent OAuth families. Never returns raw tokens or hashes. */
  listSessions(limit?: number): McpOAuthSessionSummary[];
  /** Operator-only: revoke every active token in a family. Returns the newly-revoked count. */
  revokeFamilyForOperator(familyId: string, atMs?: number): { family_id: string; revoked_count: number };
  /** Revoke every active token AND unused auth code bound to a peer (deletePeerCascade). */
  revokeAllForPeer(peerId: string, atMs?: number): number;
}

function isLoopbackHostname(hostname: string): boolean {
  const h = hostname.toLowerCase().replace(/^\[|\]$/g, "");
  return h === "localhost" || h === "127.0.0.1" || h === "::1" || h.startsWith("127.");
}

function isLoopbackIp(addr: string): boolean {
  const a = addr.trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!a) return false;
  if (a === "::1" || a === "localhost") return true;
  if (a.startsWith("::ffff:")) return a.slice("::ffff:".length).startsWith("127.");
  return a.startsWith("127.");
}

function validClientIp(raw: string | null): string {
  const value = (raw ?? "").trim();
  if (!value || value.length > 64 || /[\s,]/.test(value)) return "";
  if (!/^[0-9a-fA-F:.]+$/.test(value)) return "";
  return value.toLowerCase();
}

function sha256Hex(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

function randomToken(prefix: string): string {
  return `${prefix}_${randomBytes(32).toString("base64url")}`;
}

function safeEqualStrings(a: string, b: string): boolean {
  const ab = Buffer.from(a, "utf8");
  const bb = Buffer.from(b, "utf8");
  return ab.length === bb.length && timingSafeEqual(ab, bb);
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function noStoreHeaders(extra?: Record<string, string>): Record<string, string> {
  return { "Cache-Control": "no-store", "Pragma": "no-cache", ...(extra ?? {}) };
}

function corsHeaders(allowMethods: string): Record<string, string> {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": allowMethods,
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Max-Age": "600",
  };
}

function jsonError(error: string, description?: string, status = 400, extraHeaders?: Record<string, string>, cors = false): Response {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...noStoreHeaders(),
    ...(cors ? corsHeaders("GET, POST, OPTIONS") : {}),
    ...(extraHeaders ?? {}),
  };
  const body: Record<string, string> = { error };
  if (description) body.error_description = description;
  return new Response(JSON.stringify(body), { status, headers });
}

function normalizeResource(raw: string): string | null {
  try {
    const u = new URL(raw);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    if (u.username || u.password) return null;
    const pathname = u.pathname.replace(/\/+$/, "");
    return `${u.origin}${pathname}`;
  } catch {
    return null;
  }
}

function normalizeScope(raw: string | null | undefined): string {
  // Whitespace-separated tokens; only `mcp` and `offline_access` are defined.
  // `mcp` is always granted, `offline_access` is preserved when requested, and
  // unknown/empty/whitespace-only input collapses to `mcp` without ever
  // raising `invalid_scope` (unknown scopes are simply not granted).
  const wanted = new Set<string>();
  for (const token of (raw ?? "").split(/\s+/)) {
    const trimmed = token.trim();
    if (trimmed === "mcp" || trimmed === "offline_access") wanted.add(trimmed);
  }
  const parts = ["mcp"];
  if (wanted.has("offline_access")) parts.push("offline_access");
  return parts.join(" ");
}

function pkceChallengeValid(challenge: string): boolean {
  return /^[A-Za-z0-9_-]{43,128}$/.test(challenge);
}

function pkceVerifierValid(verifier: string): boolean {
  return /^[A-Za-z0-9\-._~]{43,128}$/.test(verifier);
}

function pkceS256Matches(verifier: string, challenge: string): boolean {
  if (!pkceVerifierValid(verifier) || !pkceChallengeValid(challenge)) return false;
  const computed = createHash("sha256").update(verifier, "ascii").digest("base64url");
  return safeEqualStrings(computed, challenge);
}

function parseBasicAuth(header: string): { id: string; secret: string } | null {
  const match = /^Basic\s+(.+)$/i.exec(header.trim());
  if (!match) return null;
  let decoded = "";
  try {
    decoded = Buffer.from(match[1], "base64").toString("utf8");
  } catch {
    return null;
  }
  const sep = decoded.indexOf(":");
  if (sep < 0) return null;
  const decode = (s: string): string => {
    try {
      return decodeURIComponent(s.replace(/\+/g, " "));
    } catch {
      return s;
    }
  };
  return { id: decode(decoded.slice(0, sep)), secret: decode(decoded.slice(sep + 1)) };
}

type BodyParams = Record<string, string>;

async function readBodyParams(req: Request): Promise<BodyParams | null> {
  const contentType = (req.headers.get("Content-Type") ?? "").toLowerCase();
  let raw = "";
  try {
    raw = await req.text();
  } catch {
    return null;
  }
  if (raw.length > 64 * 1024) return null;
  if (!raw.trim()) return {};
  if (contentType.includes("application/json")) {
    try {
      const parsed = JSON.parse(raw) as unknown;
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
      const out: BodyParams = {};
      for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
        if (typeof v === "string") out[k] = v;
      }
      return out;
    } catch {
      return null;
    }
  }
  // Default/fallback: application/x-www-form-urlencoded.
  if (contentType && !contentType.includes("application/x-www-form-urlencoded")) {
    // Still try urlencoded parsing for clients that omit/garble the header.
  }
  try {
    const params = new URLSearchParams(raw);
    const out: BodyParams = {};
    for (const [k, v] of params.entries()) out[k] = v;
    return out;
  } catch {
    return null;
  }
}

async function readJsonObject(req: Request): Promise<Record<string, unknown> | null> {
  let raw = "";
  try {
    raw = await req.text();
  } catch {
    return null;
  }
  if (raw.length > 64 * 1024) return null;
  if (!raw.trim()) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
}

function parseRedirectUris(body: Record<string, unknown>, form: BodyParams | null): { uris: string[]; error?: string } {
  let list: unknown = body.redirect_uris;
  if (list === undefined && form) {
    const all = new URLSearchParams();
    void all;
    if (form.redirect_uris) list = [form.redirect_uris];
  }
  if (typeof list === "string") {
    // Form clients may send either a single URI or a JSON array string.
    if (list.trim().startsWith("[")) {
      try {
        list = JSON.parse(list);
      } catch {
        list = [list];
      }
    } else {
      list = [list];
    }
  }
  if (!Array.isArray(list) || list.length === 0 || list.length > 10) {
    return { uris: [], error: "redirect_uris must be a non-empty array (max 10)" };
  }
  const uris: string[] = [];
  for (const entry of list) {
    if (typeof entry !== "string" || !entry.trim() || entry.length > 1024) {
      return { uris: [], error: "invalid redirect_uri" };
    }
    let parsed: URL;
    try {
      parsed = new URL(entry);
    } catch {
      return { uris: [], error: "invalid redirect_uri" };
    }
    if (parsed.username || parsed.password || parsed.hash) {
      return { uris: [], error: "redirect_uri must not contain userinfo or fragment" };
    }
    const proto = parsed.protocol;
    if (proto !== "https:") {
      if (!(proto === "http:" && isLoopbackHostname(parsed.hostname))) {
        return { uris: [], error: "redirect_uri must use https (http allowed only for localhost/127.0.0.1)" };
      }
    }
    uris.push(entry);
  }
  return { uris };
}

export function createMcpOAuthModule(options: McpOAuthOptions): McpOAuthModule {
  const { db, hubToken } = options;
  const hubId = options.hubId ?? "default";
  const now = options.now ?? (() => Date.now());
  const enabled = options.enabled ?? (
    Boolean(hubToken) && ((process.env.CLAUDE_PEERS_MCP_OAUTH ?? "1").trim() !== "0")
  );
  const rawFamilyMaxTtlMs = options.familyMaxTtlMs;
  const familyMaxTtlMs = typeof rawFamilyMaxTtlMs === "number" && Number.isFinite(rawFamilyMaxTtlMs) && rawFamilyMaxTtlMs > 0
    ? Math.floor(rawFamilyMaxTtlMs)
    : FAMILY_MAX_TTL_MS;

  if (!enabled) {
    const disabledMetadataUrl = (req: Request, url: URL): string => {
      let origin = resolveOrigin(req, url);
      if (!origin) {
        try {
          origin = new URL(options.fallbackOrigin?.(req, url) ?? "").origin;
        } catch {
          origin = "";
        }
      }
      return `${origin}/.well-known/oauth-protected-resource`;
    };
    return {
      enabled: false,
      handlePublicRoute: () => null,
      canonicalOrigin: (req, url) => resolveOrigin(req, url),
      canonicalResource: (req, url) => {
        const origin = resolveOrigin(req, url);
        return origin ? `${origin}/mcp` : "";
      },
      resourceMetadataUrl: disabledMetadataUrl,
      wwwAuthenticate: (req, url) => `Bearer resource_metadata="${disabledMetadataUrl(req, url)}", scope="mcp"`,
      bearerToken: (req) => {
        const auth = req.headers.get("Authorization") ?? "";
        return auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
      },
      validAccessToken: () => null,
      accessInfoForRequest: () => null,
      cleanup: () => {},
      startCleanup: () => () => {},
      listSessions: () => [],
      revokeFamilyForOperator: (familyId) => ({ family_id: familyId, revoked_count: 0 }),
      revokeAllForPeer: () => 0,
    };
  }

  // --- schema (idempotent, hub_id multi-tenant ready) -----------------------
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_clients (
      client_id TEXT PRIMARY KEY,
      client_secret_hash TEXT,
      client_name TEXT NOT NULL,
      redirect_uris_json TEXT NOT NULL,
      token_endpoint_auth_method TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      last_token_at INTEGER
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_authorize_requests (
      nonce_hash TEXT PRIMARY KEY,
      client_id TEXT NOT NULL,
      redirect_uri TEXT NOT NULL,
      code_challenge TEXT NOT NULL,
      code_challenge_method TEXT NOT NULL,
      resource TEXT NOT NULL,
      state TEXT NOT NULL,
      scope TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      used INTEGER NOT NULL DEFAULT 0
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_codes (
      code_hash TEXT PRIMARY KEY,
      client_id TEXT NOT NULL,
      redirect_uri TEXT NOT NULL,
      code_challenge TEXT NOT NULL,
      resource TEXT NOT NULL,
      scope TEXT NOT NULL,
      alias TEXT NOT NULL DEFAULT '',
      peer_id TEXT,
      token_fingerprint TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      used_at INTEGER
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_tokens (
      token_hash TEXT PRIMARY KEY,
      kind TEXT NOT NULL,
      family_id TEXT NOT NULL,
      client_id TEXT NOT NULL,
      resource TEXT NOT NULL,
      scope TEXT NOT NULL,
      alias TEXT NOT NULL DEFAULT '',
      peer_id TEXT,
      token_fingerprint TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      family_expires_at INTEGER,
      used_at INTEGER,
      revoked_at INTEGER
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_family ON mcp_oauth_tokens(family_id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_expires ON mcp_oauth_tokens(expires_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_codes_expires ON mcp_oauth_codes(expires_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_requests_expires ON mcp_oauth_authorize_requests(expires_at)");
  // idx_mcp_oauth_tokens_peer / idx_mcp_oauth_codes_peer are created strictly
  // AFTER the ALTER TABLE migrations below, never here: on a real legacy
  // (pre-peer_id) database the CREATE TABLE IF NOT EXISTS statements above are
  // no-ops, so indexing peer_id before the column exists crashed startup with
  // `SQLiteError: no such column: peer_id` (PR #506 blocker 1).

  // --- additive migrations (idempotent; existing DBs keep every row) --------
  // Immutable peer binding: `peer_id` is resolved exactly once at approval and
  // copied to every token the code mints. Legacy rows are NEVER backfilled by
  // alias: an alias string alone cannot prove the current peer is the peer the
  // operator originally approved (aliases can be deleted and re-registered by
  // anyone), so pre-migration rows fail closed below and require a fresh OAuth
  // approval instead of an alias guess.
  function tableColumns(table: string): Set<string> {
    const rows = db.query(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
    return new Set(rows.map((r) => r.name));
  }
  const codeColumns = tableColumns("mcp_oauth_codes");
  if (!codeColumns.has("peer_id")) db.run("ALTER TABLE mcp_oauth_codes ADD COLUMN peer_id TEXT");
  const tokenColumns = tableColumns("mcp_oauth_tokens");
  if (!tokenColumns.has("peer_id")) db.run("ALTER TABLE mcp_oauth_tokens ADD COLUMN peer_id TEXT");
  if (!tokenColumns.has("family_expires_at")) db.run("ALTER TABLE mcp_oauth_tokens ADD COLUMN family_expires_at INTEGER");
  // Peer-id indexes only once the columns are guaranteed to exist: fresh
  // databases got them from CREATE TABLE above, legacy databases from the
  // ALTER TABLE migrations that just ran.
  if (tableColumns("mcp_oauth_tokens").has("peer_id")) {
    db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_peer ON mcp_oauth_tokens(peer_id)");
  }
  if (tableColumns("mcp_oauth_codes").has("peer_id")) {
    db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_codes_peer ON mcp_oauth_codes(peer_id)");
  }

  // Fail closed on legacy rows without an immutable peer binding (blocker 2):
  // every pre-migration token is revoked and every unused pre-migration code
  // is consumed, so a deleted + re-created same-alias peer can never inherit a
  // pre-migration token and `revokeAllForPeer` can never miss an active token
  // (rows without a peer binding are never active). COALESCE keeps the original
  // revocation timestamp, so re-running the migration stays idempotent.
  const migrationAt = now();
  db.run(
    "UPDATE mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE peer_id IS NULL OR peer_id = ''",
    [migrationAt],
  );
  db.run(
    "UPDATE mcp_oauth_codes SET used_at = COALESCE(used_at, ?) WHERE used_at IS NULL AND (peer_id IS NULL OR peer_id = '')",
    [migrationAt],
  );
  // Family-consistent absolute ceiling for legacy rows (blocker 3): every row
  // in a family shares family_expires_at = MIN(created_at) + familyMaxTtlMs
  // (anchored at the family's first issue, never the migration instant, never
  // per-row), so rotated rows cannot slide the ceiling forward. Families whose
  // rows never got an immutable peer binding (legacy peer_id IS NULL, or a
  // pruned root with no bound rows left) fail closed above instead of being
  // handed a freshly invented ceiling: they stay revoked, family_expires_at
  // stays NULL, and re-approval is required.
  db.run(
    `UPDATE mcp_oauth_tokens
     SET family_expires_at = (
       SELECT MIN(s.created_at) FROM mcp_oauth_tokens AS s
       WHERE s.hub_id = mcp_oauth_tokens.hub_id AND s.family_id = mcp_oauth_tokens.family_id
     ) + ?
     WHERE family_expires_at IS NULL AND peer_id IS NOT NULL AND peer_id != ''`,
    [familyMaxTtlMs],
  );

  const tokenFingerprint = createHmac("sha256", hubToken).update("mcp-oauth").digest("hex");
  const fingerprintOk = (stored: string | null | undefined): boolean => {
    if (!stored) return false;
    return safeEqualStrings(stored, tokenFingerprint);
  };

  // --- rate limiting + global failed-login backoff --------------------------
  const ipBuckets = new Map<string, { start: number; count: number }>();
  let ipBucketsPrunedAt = 0;
  let loginFailures = 0;
  let loginBackoffUntil = 0;

  function requestIp(req: Request): string {
    let remote = "";
    try {
      remote = options.getRemoteAddr?.(req) ?? "";
    } catch {
      remote = "";
    }
    // CF-Connecting-IP is only trustworthy when the request arrived through the
    // local Cloudflare tunnel (remote address is loopback).
    if (isLoopbackIp(remote)) {
      const cf = validClientIp(req.headers.get("CF-Connecting-IP"));
      if (cf) return cf;
    }
    return remote || "unknown";
  }

  function rateLimit(scope: string, req: Request, atMs: number): { ok: boolean; retryAfter: number } {
    // Prune expired buckets at most once per window so the Map cannot grow
    // unbounded across many distinct client IPs.
    if (atMs - ipBucketsPrunedAt >= RATE_LIMIT_WINDOW_MS) {
      ipBucketsPrunedAt = atMs;
      for (const [key, bucket] of ipBuckets) {
        if (atMs - bucket.start >= RATE_LIMIT_WINDOW_MS) ipBuckets.delete(key);
      }
    }
    const ip = requestIp(req);
    const key = `${scope}:${ip}`;
    const bucket = ipBuckets.get(key);
    if (!bucket || atMs - bucket.start >= RATE_LIMIT_WINDOW_MS) {
      ipBuckets.set(key, { start: atMs, count: 1 });
      return { ok: true, retryAfter: 0 };
    }
    bucket.count += 1;
    if (bucket.count > RATE_LIMIT_MAX) {
      return { ok: false, retryAfter: Math.max(1, Math.ceil((bucket.start + RATE_LIMIT_WINDOW_MS - atMs) / 1000)) };
    }
    return { ok: true, retryAfter: 0 };
  }

  function recordLoginFailure(atMs: number): void {
    loginFailures += 1;
    if (loginFailures >= LOGIN_FAILURE_THRESHOLD) {
      const delay = Math.min(
        LOGIN_BACKOFF_CAP_MS,
        LOGIN_BACKOFF_BASE_MS * 2 ** Math.min(loginFailures - LOGIN_FAILURE_THRESHOLD, 6),
      );
      loginBackoffUntil = atMs + delay;
    }
  }

  function resetLoginFailures(): void {
    loginFailures = 0;
    loginBackoffUntil = 0;
  }

  // --- origin / resource -----------------------------------------------------
  function resolveOrigin(req: Request, url: URL): string {
    // Reuse the broker's public origin configuration (CLAUDE_PEERS_PUBLIC_URL /
    // PEERS_PUBLIC_URL) so issuer and aud never drift between requests. When no
    // public URL is configured (local dev), only loopback request origins are
    // accepted; arbitrary Host headers are never trusted as a canonical issuer.
    const configured = (process.env.CLAUDE_PEERS_PUBLIC_URL ?? process.env.PEERS_PUBLIC_URL ?? "").trim();
    if (configured) {
      try {
        const parsed = new URL(configured);
        if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.origin;
      } catch {}
      return "";
    }
    let candidate = "";
    try {
      candidate = options.fallbackOrigin?.(req, url) ?? "";
    } catch {
      candidate = "";
    }
    if (!candidate) return "";
    try {
      const parsed = new URL(candidate);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
      if (isLoopbackHostname(parsed.hostname)) return parsed.origin;
      return "";
    } catch {
      return "";
    }
  }

  function canonicalOrigin(req: Request, url: URL): string {
    return resolveOrigin(req, url);
  }

  function canonicalResource(req: Request, url: URL): string {
    const origin = resolveOrigin(req, url);
    return origin ? `${origin}/mcp` : "";
  }

  function bearerToken(req: Request): string {
    const auth = req.headers.get("Authorization") ?? "";
    return auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  }

  function resourceMetadataUrl(req: Request, url: URL): string {
    let origin = resolveOrigin(req, url);
    if (!origin) {
      try {
        origin = options.fallbackOrigin?.(req, url) ?? "";
        const u = new URL(origin);
        origin = u.origin;
      } catch {
        origin = "";
      }
    }
    return `${origin}/.well-known/oauth-protected-resource`;
  }

  function wwwAuthenticate(req: Request, url: URL): string {
    return `Bearer resource_metadata="${resourceMetadataUrl(req, url)}", scope="mcp"`;
  }

  // --- token validation ------------------------------------------------------
  function validAccessToken(token: string, expectedResource: string, atMs?: number): McpOAuthAccessInfo | null {
    if (!token || !expectedResource) return null;
    const at = atMs ?? now();
    const hash = sha256Hex(token);
    const row = db.query("SELECT * FROM mcp_oauth_tokens WHERE token_hash = ?").get(hash) as McpOAuthTokenRow | null;
    if (!row) return null;
    if (row.kind !== "access") return null;
    if (row.revoked_at !== null) return null;
    if (row.used_at !== null) return null;
    // Fail closed on legacy rows without an immutable peer binding (blocker
    // 2): a token that never recorded which peer the operator approved can
    // never prove its sender — an alias match proves nothing once the alias
    // could have been deleted and re-registered — so it is 401 invalid_token.
    if (row.peer_id === null || row.peer_id === undefined || String(row.peer_id).trim() === "") return null;
    if (row.expires_at <= at) return null;
    // Belt-and-braces: the absolute family ceiling always bounds access tokens
    // too, even for rows written before the clamp existed.
    if (row.family_expires_at !== null && row.family_expires_at <= at) return null;
    if (row.resource !== expectedResource) return null;
    if (row.hub_id !== hubId) return null;
    if (!fingerprintOk(row.token_fingerprint)) return null;
    return {
      client_id: row.client_id,
      family_id: row.family_id,
      peer_id: row.peer_id ?? null,
      alias: row.alias,
      resource: row.resource,
      scope: row.scope,
    };
  }

  function accessInfoForRequest(req: Request, url: URL): McpOAuthAccessInfo | null {
    const token = bearerToken(req);
    const resource = canonicalResource(req, url);
    return validAccessToken(token, resource);
  }

  // --- cleanup ---------------------------------------------------------------
  function cleanup(nowMs?: number): void {
    const at = nowMs ?? now();
    db.run("DELETE FROM mcp_oauth_authorize_requests WHERE expires_at <= ? OR used = 1", [at]);
    db.run("DELETE FROM mcp_oauth_codes WHERE expires_at <= ? OR used_at IS NOT NULL", [at]);
    db.run("DELETE FROM mcp_oauth_tokens WHERE expires_at <= ?", [at]);
    db.run("DELETE FROM mcp_oauth_clients WHERE last_token_at IS NULL AND created_at < ?", [at - STALE_CLIENT_MS]);
  }

  function startCleanup(intervalMs = 60 * 60 * 1000): () => void {
    if (!Number.isFinite(intervalMs) || intervalMs <= 0) return () => {};
    const timer = setInterval(() => {
      try {
        cleanup();
      } catch {
        /* cleanup failures must never crash the broker */
      }
    }, intervalMs);
    (timer as unknown as { unref?: () => void }).unref?.();
    return () => clearInterval(timer);
  }

  // --- HTTP helpers ----------------------------------------------------------
  function metaBaseHeaders(cors: boolean): Record<string, string> {
    return {
      "Content-Type": "application/json",
      ...noStoreHeaders(),
      ...(cors ? corsHeaders("GET, POST, OPTIONS") : {}),
    };
  }

  function htmlPage(title: string, body: string, status = 200, formActionExtra = ""): Response {
    const html = `<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${escapeHtml(title)}</title>
<style>
:root{color-scheme:dark;--bg:#101722;--panel:#172132;--border:#31425c;--text:#e8eef8;--soft:#c2d0e4;--muted:#a8b6cc;--teal:#2dd4bf;--input:#101722;--btn:#1d2b40;--err:#ffacba;--errbg:#2a1720}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);color:var(--text);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans KR",sans-serif;padding:20px}
main{width:min(460px,100%);background:var(--panel);border:1px solid var(--border);border-radius:16px;padding:24px}
h1{font-size:20px;margin:0 0 6px;letter-spacing:-.3px}
p{margin:0 0 12px;color:var(--soft);font-size:13px}
.kv{border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin:12px 0;background:var(--input)}
.kv div{display:flex;gap:8px;justify-content:space-between;padding:3px 0;font-size:12px}
.kv span:first-child{color:var(--muted)}
.kv span:last-child{color:var(--text);font-weight:600;overflow-wrap:anywhere;text-align:right}
label{display:block;font-size:12px;color:var(--soft);margin:12px 0 5px}
input[type=password],input[type=text]{width:100%;padding:10px 12px;border-radius:8px;border:1px solid var(--border);background:var(--input);color:var(--text);font:inherit}
input:focus-visible,button:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
.actions{display:flex;gap:10px;margin-top:18px}
button{flex:1;padding:10px 14px;border-radius:9px;border:1px solid var(--border);background:var(--btn);color:var(--text);font:inherit;font-weight:600;font-size:13px;cursor:pointer;transition:border-color .15s,background .15s}
button.approve{background:#10332f;border-color:#28635a;color:#9bf5e5}
button:hover{border-color:var(--teal)}
button:active{transform:scale(.98)}
.err{margin:12px 0;padding:9px 11px;border-radius:8px;border:1px solid #713746;background:var(--errbg);color:var(--err);font-size:12px}
.hint{font-size:11px;color:var(--muted);margin-top:12px}
@media (prefers-color-scheme: light){:root{color-scheme:light;--bg:#fbfcfe;--panel:#fff;--border:#dfe5ee;--text:#132c46;--soft:#334d68;--muted:#52657b;--teal:#0f766e;--input:#fff;--btn:#f5f7fb;--err:#be123c;--errbg:#fff1f2}button.approve{background:#0f766e;border-color:#0d9488;color:#fff}}
</style>
</head>
<body><main>${body}</main></body>
</html>`;
    return new Response(html, {
      status,
      headers: noStoreHeaders({
        "Content-Type": "text/html; charset=utf-8",
        "Content-Security-Policy": `default-src 'none'; style-src 'unsafe-inline'; form-action 'self'${formActionExtra ? ` ${formActionExtra}` : ""}; frame-ancestors 'none'`,
        "X-Frame-Options": "DENY",
        // same-origin (not no-referrer): the Fetch spec makes browsers send
        // "Origin: null" on same-origin form POSTs under no-referrer, which the
        // CSRF check on the approval POST would 403-reject. same-origin still
        // strips the referrer on cross-origin redirects.
        "Referrer-Policy": "same-origin",
      }),
    });
  }

  function errorPage(status: number, code: string, message: string): Response {
    return htmlPage(
      `OAuth error: ${code}`,
      `<h1>연결할 수 없습니다 / Cannot connect</h1>
<p class="err">${escapeHtml(code)}: ${escapeHtml(message)}</p>
<p>허브 관리자에게 문의하거나 Claude/ChatGPT 커넥터 설정을 다시 확인하세요.</p>
<p lang="en">Ask the hub operator for help, or re-check the connector settings in Claude/ChatGPT.</p>`,
      status,
    );
  }

  function redirectWithError(
    redirectUri: string,
    state: string,
    error: string,
    description?: string,
  ): Response {
    const target = new URL(redirectUri);
    target.searchParams.set("error", error);
    if (description) target.searchParams.set("error_description", description);
    if (state) target.searchParams.set("state", state);
    return new Response(null, {
      status: 302,
      headers: noStoreHeaders({ "Location": target.toString(), "Referrer-Policy": "no-referrer" }),
    });
  }

  function redirectWithCode(
    redirectUri: string,
    state: string,
    code: string,
  ): Response {
    const target = new URL(redirectUri);
    target.searchParams.set("code", code);
    if (state) target.searchParams.set("state", state);
    return new Response(null, {
      status: 302,
      headers: noStoreHeaders({ "Location": target.toString(), "Referrer-Policy": "no-referrer" }),
    });
  }

  function getClient(clientId: string): McpOAuthClientRow | null {
    if (!clientId) return null;
    return (db.query("SELECT * FROM mcp_oauth_clients WHERE client_id = ?").get(clientId) as McpOAuthClientRow | null) ?? null;
  }

  function clientRedirectUris(client: McpOAuthClientRow): string[] {
    try {
      const parsed = JSON.parse(client.redirect_uris_json) as unknown;
      return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
    } catch {
      return [];
    }
  }

  function issuerFor(req: Request, url: URL): string {
    return resolveOrigin(req, url);
  }

  // --- dynamic client registration (POST /register) -------------------------
  async function handleRegister(req: Request, url: URL, atMs: number): Promise<Response> {
    const limited = rateLimit("register", req, atMs);
    if (!limited.ok) {
      return jsonError(
        "temporarily_unavailable",
        "too many registration requests",
        429,
        { "Retry-After": String(limited.retryAfter) },
        true,
      );
    }
    let body: Record<string, unknown> | null = null;
    let form: BodyParams | null = null;
    const contentType = (req.headers.get("Content-Type") ?? "").toLowerCase();
    if (contentType.includes("application/json")) {
      body = await readJsonObject(req);
    } else {
      form = await readBodyParams(req);
      body = form ? { ...form } : null;
    }
    if (!body) return jsonError("invalid_client_metadata", "invalid registration payload", 400, undefined, true);

    const parsedUris = parseRedirectUris(body, form);
    if (parsedUris.error) {
      return jsonError("invalid_redirect_uri", parsedUris.error, 400, undefined, true);
    }
    const redirectUris = parsedUris.uris;

    const rawName = typeof body.client_name === "string" ? body.client_name.trim() : "";
    const clientName = (rawName || "MCP Client").slice(0, 120);
    const rawMethod = typeof body.token_endpoint_auth_method === "string"
      ? body.token_endpoint_auth_method.trim()
      : "";
    // RFC 7591: omitted token_endpoint_auth_method defaults to client_secret_basic.
    const authMethod = rawMethod || "client_secret_basic";
    if (!["none", "client_secret_post", "client_secret_basic"].includes(authMethod)) {
      return jsonError("invalid_client_metadata", "unsupported token_endpoint_auth_method", 400, undefined, true);
    }

    cleanup(atMs);
    const countRow = db.query("SELECT COUNT(*) AS n FROM mcp_oauth_clients").get() as { n: number };
    const currentCount = Number(countRow?.n ?? 0);
    if (currentCount >= MAX_CLIENTS) {
      // Keep unredeemed clients for 30 days under normal volume for auditability;
      // under cap saturation, evict the oldest unredeemed rows (>24h) so
      // abandoned/spam registrations cannot lock out new connectors.
      const needed = currentCount - MAX_CLIENTS + 1;
      const stale = db.query(
        `SELECT client_id FROM mcp_oauth_clients
         WHERE last_token_at IS NULL AND created_at < ?
           AND NOT EXISTS (
             SELECT 1 FROM mcp_oauth_authorize_requests r
             WHERE r.client_id = mcp_oauth_clients.client_id AND r.used = 0 AND r.expires_at > ?
           )
           AND NOT EXISTS (
             SELECT 1 FROM mcp_oauth_codes c
             WHERE c.client_id = mcp_oauth_clients.client_id AND c.used_at IS NULL AND c.expires_at > ?
           )
         ORDER BY created_at ASC LIMIT ?`,
      ).all(atMs - EVICT_UNREDEEMED_CLIENT_AFTER_MS, atMs, atMs, needed) as Array<{ client_id: string }>;
      if (stale.length > 0) {
        const ph = stale.map(() => "?").join(", ");
        db.run(`DELETE FROM mcp_oauth_clients WHERE client_id IN (${ph})`, stale.map((r) => r.client_id));
      }
      const recount = db.query("SELECT COUNT(*) AS n FROM mcp_oauth_clients").get() as { n: number };
      if (Number(recount?.n ?? 0) >= MAX_CLIENTS) {
        return jsonError("temporarily_unavailable", "client registration limit reached", 429, undefined, true);
      }
    }

    const clientId = randomToken("mcp_client");
    const clientSecret = authMethod === "none" ? null : randomToken("mcp_secret");
    const nowIso = atMs;
    db.run(
      `INSERT INTO mcp_oauth_clients
        (client_id, client_secret_hash, client_name, redirect_uris_json,
         token_endpoint_auth_method, hub_id, created_at, last_token_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, NULL)`,
      [
        clientId,
        clientSecret ? sha256Hex(clientSecret) : null,
        clientName,
        JSON.stringify(redirectUris),
        authMethod,
        hubId,
        nowIso,
      ],
    );
    const payload: Record<string, unknown> = {
      client_id: clientId,
      client_id_issued_at: Math.floor(atMs / 1000),
      redirect_uris: redirectUris,
      client_name: clientName,
      grant_types: ["authorization_code", "refresh_token"],
      response_types: ["code"],
      token_endpoint_auth_method: authMethod,
      scope: "mcp",
    };
    if (clientSecret) {
      payload.client_secret = clientSecret;
      payload.client_secret_expires_at = 0;
    }
    return new Response(JSON.stringify(payload), {
      status: 201,
      headers: { ...metaBaseHeaders(true) },
    });
  }

  function isReservedOAuthAlias(alias: string): boolean {
    const key = alias.trim().normalize("NFKC").toLowerCase();
    return key === "hubbot" || key === "dashboard";
  }

  function isPrivilegedPeerRow(row: { id?: string | null; role?: string | null; kind?: string | null }): boolean {
    const idLower = (row.id ?? "").trim().toLowerCase();
    const roleLower = (row.role ?? "").trim().toLowerCase();
    const kindLower = (row.kind ?? "").trim().toLowerCase();
    return idLower === "hubbot" || idLower === "dashboard" || roleLower === "human" || kindLower === "openbot-host";
  }

  function existingPeerAliasInfo(alias: string): { existing: string; suggested: string; privileged: boolean } | null {
    const trimmed = alias.trim();
    if (!trimmed) return null;
    const key = trimmed.normalize("NFKC").toLowerCase();
    try {
      const hit = db
        .query(
          `SELECT alias, id, role, kind FROM peers
           WHERE alias_key = ? OR LOWER(id) = ? OR LOWER(TRIM(COALESCE(alias, ''))) = ?
           LIMIT 1`,
        )
        .get(key, key, key) as { alias: string | null; id: string; role: string | null; kind: string | null } | null;
      if (!hit) return null;
      const all = db
        .query("SELECT id, alias, alias_key FROM peers")
        .all() as Array<{ id: string; alias: string | null; alias_key: string | null }>;
      const taken = new Set<string>();
      for (const r of all) {
        if (r.id) taken.add(r.id.normalize("NFKC").toLowerCase());
        if (r.alias_key) taken.add(r.alias_key.normalize("NFKC").toLowerCase());
        if (r.alias) taken.add(r.alias.trim().normalize("NFKC").toLowerCase());
      }
      let suggested = `${trimmed}-2`;
      for (let n = 2; n < 100; n += 1) {
        const cand = /^[A-Za-z0-9_-]+$/.test(trimmed) ? `${trimmed}-${n}` : `${trimmed}${n}`;
        if (!taken.has(cand.normalize("NFKC").toLowerCase())) {
          suggested = cand;
          break;
        }
      }
      return { existing: hit.alias || hit.id || trimmed, suggested, privileged: isPrivilegedPeerRow(hit) };
    } catch {
      return null;
    }
  }

  // --- authorization endpoint (GET/POST /oauth/authorize) --------------------
  function renderAuthorizePage(input: {
    nonce: string;
    clientName: string;
    redirectHost: string;
    redirectOrigin: string;
    resource: string;
    scope: string;
    botNameValue?: string;
    errorMessage?: string | null;
    duplicateWarning?: { existing: string; suggested: string } | null;
    status?: number;
    /** True when an operator cookie / CF Access identity already authenticated this browser. */
    operatorSession?: boolean;
  }): Response {
    const botName = input.botNameValue ?? input.clientName;
    const errHtml = input.errorMessage
      ? `<p class="err" role="alert">${escapeHtml(input.errorMessage)}</p>`
      : "";
    const dupHtml = input.duplicateWarning
      ? `<div class="err"><strong>이미 있는 봇 이름입니다: ${escapeHtml(input.duplicateWarning.existing)}</strong><br>
새 계정이면 <b>새 계정 연결</b>을, 30일 뒤 재로그인 등 같은 계정이면 <b>다시 로그인</b>을 고르고 허브 토큰을 다시 입력해 주세요.<br>
<span lang="en">This bot name already exists. Choose <b>New account</b> (keeps accounts separate) or <b>Reconnect existing</b> (same account), and re-enter the hub token.</span></div>
<input type="hidden" name="existing_bot_name" value="${escapeHtml(input.duplicateWarning.existing)}">
<div style="display:flex;flex-direction:column;gap:6px;margin:10px 0 4px">
 <label style="display:flex;align-items:center;gap:8px;font-weight:600;margin:0"><input type="radio" name="connect_mode" value="new" checked> 새 계정 연결 (아래 제안 이름 <code>${escapeHtml(input.duplicateWarning.suggested)}</code> 사용) / New account</label>
 <label style="display:flex;align-items:center;gap:8px;font-weight:600;margin:0"><input type="radio" name="connect_mode" value="reconnect"> 다시 로그인 (기존 <code>${escapeHtml(input.duplicateWarning.existing)}</code> 봇으로 이어서 연결) / Reconnect existing</label>
</div>`
      : "";
    const operator = input.operatorSession === true;
    const introHtml = operator
      ? `<p>아래 AI 앱이 이 허브의 MCP 엔드포인트에 연결하려고 합니다. 운영자 세션으로 로그인되어 있어 허브 토큰 입력 없이 한 번에 승인할 수 있습니다.</p>
<p lang="en">An AI app below wants to connect to this hub's MCP endpoint. You are signed in as the hub operator, so you can approve in one click without entering the hub token.</p>`
      : `<p>아래 AI 앱이 이 허브의 MCP 엔드포인트에 연결하려고 합니다. 대시보드 접속 때 사용하는 허브 토큰(기존 비밀번호)을 입력하고 승인하세요.</p>
<p lang="en">An AI app below wants to connect to this hub's MCP endpoint. Enter the hub token you use to sign in to the dashboard (your existing password) to approve.</p>`;
    // The raw hub token is never shown to (or required from) an already
    // authenticated operator; every other security check (same-origin CSRF,
    // single-use nonce, PKCE, duplicate/privileged bot names) still applies.
    const tokenFieldHtml = operator
      ? `<p class="hint" style="margin:12px 0 0">운영자 세션으로 확인되었습니다 (대시보드 쿠키 또는 Cloudflare Access). / Verified operator session (dashboard cookie or Cloudflare Access).</p>`
      : `<label for="hub_token">허브 토큰 (대시보드 접속과 동일) / Hub token (same as dashboard login)</label>
 <input id="hub_token" name="hub_token" type="password" required autocomplete="off" spellcheck="false">`;
    const body = `<h1>허브 연결 승인</h1>
${introHtml}
<div class="kv">
 <div><span>앱 / App</span><span>${escapeHtml(input.clientName)}</span></div>
 <div><span>연결 대상 / Redirect host</span><span>${escapeHtml(input.redirectHost)}</span></div>
 <div><span>리소스 / Resource</span><span>${escapeHtml(input.resource)}</span></div>
 <div><span>권한 / Scope</span><span>${escapeHtml(input.scope)}</span></div>
</div>
<form method="post" action="/oauth/authorize" autocomplete="off">
 <input type="hidden" name="nonce" value="${escapeHtml(input.nonce)}">
 ${errHtml}
 ${dupHtml}
 ${tokenFieldHtml}
 <label for="bot_name">봇 이름 (Bot name)</label>
 <input id="bot_name" name="bot_name" type="text" maxlength="80" value="${escapeHtml(botName)}" autocomplete="off">
 <p class="hint">계정마다 다른 이름을 적으세요 (예: Claude-2). / Use a unique name per account.</p>
 <div class="actions">
  <button type="submit" name="decision" value="approve" class="approve">승인 / Approve</button>
  <button type="submit" name="decision" value="deny">거절 / Reject</button>
 </div>
</form>
<p class="hint">토큰은 저장되거나 로그에 남지 않습니다. The token is never stored or logged.</p>`;
    // Browsers enforce CSP form-action on the redirect that follows the form
    // POST, so the (already exact-matched) registered redirect origin must be
    // allowed alongside 'self' or the approval 302 would be blocked.
    return htmlPage("허브 연결 승인 / Approve hub connection", body, input.status ?? 200, input.redirectOrigin);
  }

  /** True when the injected operator check accepts this request (never throws). */
  async function isOperatorRequest(req: Request): Promise<boolean> {
    const check = options.isAuthorizedOperator;
    if (!check) return false;
    try {
      return Boolean(await check(req));
    } catch {
      return false;
    }
  }

  async function handleAuthorizeGet(req: Request, url: URL, atMs: number): Promise<Response> {
    const origin = issuerFor(req, url);
    if (!origin) return errorPage(500, "temporarily_unavailable", "public origin is not configured");
    const clientId = (url.searchParams.get("client_id") ?? "").trim();
    const redirectUri = url.searchParams.get("redirect_uri") ?? "";
    const state = url.searchParams.get("state") ?? "";
    if (state.length > 2048) return errorPage(400, "invalid_request", "state is too long");

    const client = getClient(clientId);
    // Unknown client_id or unregistered redirect_uri must NEVER redirect
    // (open-redirect protection): show an inert error page instead.
    if (!client) return errorPage(400, "invalid_client", "unknown client_id");
    const registered = clientRedirectUris(client);
    if (!redirectUri || !registered.includes(redirectUri)) {
      return errorPage(400, "invalid_request", "redirect_uri is not registered for this client");
    }

    const responseType = (url.searchParams.get("response_type") ?? "").trim();
    if (responseType !== "code") {
      return redirectWithError(redirectUri, state, "unsupported_response_type", "response_type must be code");
    }
    const challenge = url.searchParams.get("code_challenge") ?? "";
    const challengeMethod = (url.searchParams.get("code_challenge_method") ?? "").trim();
    if (challengeMethod !== "S256" || !pkceChallengeValid(challenge)) {
      return redirectWithError(redirectUri, state, "invalid_request", "PKCE S256 code_challenge is required");
    }
    const expectedResource = `${origin}/mcp`;
    const rawResource = url.searchParams.get("resource");
    let resource = expectedResource;
    if (rawResource !== null && rawResource.trim() !== "") {
      const normalized = normalizeResource(rawResource);
      if (!normalized || normalized !== expectedResource) {
        return redirectWithError(redirectUri, state, "invalid_target", "resource does not match this MCP endpoint");
      }
      resource = normalized;
    }
    const scope = normalizeScope(url.searchParams.get("scope"));
    // An operator already authenticated elsewhere (dashboard cookie / CF
    // Access) gets the 1-click form: no raw hub token is shown or required.
    const operatorSession = await isOperatorRequest(req);
    cleanup(atMs);
    const nonce = randomToken("mcp_nonce");
    const nonceHash = sha256Hex(nonce);
    db.run(
      `INSERT INTO mcp_oauth_authorize_requests
        (nonce_hash, client_id, redirect_uri, code_challenge, code_challenge_method,
         resource, state, scope, hub_id, created_at, expires_at, used)
       VALUES (?, ?, ?, ?, 'S256', ?, ?, ?, ?, ?, ?, 0)`,
      [nonceHash, client.client_id, redirectUri, challenge, resource, state, scope, hubId, atMs, atMs + AUTHORIZE_REQUEST_TTL_MS],
    );
    const redirectTarget = new URL(redirectUri);
    return renderAuthorizePage({
      nonce,
      clientName: client.client_name,
      redirectHost: redirectTarget.host,
      redirectOrigin: redirectTarget.origin,
      resource,
      scope,
      operatorSession,
    });
  }

  async function handleAuthorizePost(req: Request, url: URL, atMs: number): Promise<Response> {
    const limited = rateLimit("authorize", req, atMs);
    if (!limited.ok) {
      return htmlPage(
        "요청이 너무 많습니다 / Too many requests",
        `<h1>요청이 너무 많습니다</h1><p class="err">잠시 후 다시 시도하세요. Too many attempts; try again shortly.</p>`,
        429,
      );
    }
    if (atMs < loginBackoffUntil) {
      const retry = Math.max(1, Math.ceil((loginBackoffUntil - atMs) / 1000));
      const resp = htmlPage(
        "잠시 후 다시 시도하세요 / Try again later",
        `<h1>잠시 후 다시 시도하세요</h1><p class="err">로그인 실패가 많아 잠시 제한했습니다. Too many failed logins; try again shortly.</p>`,
        429,
      );
      resp.headers.set("Retry-After", String(retry));
      return resp;
    }

    const origin = issuerFor(req, url);
    const originHeader = req.headers.get("Origin");
    if (originHeader && origin) {
      let normalized = "";
      try {
        normalized = new URL(originHeader).origin;
      } catch {
        normalized = "";
      }
      if (normalized !== origin) {
        return errorPage(403, "invalid_request", "cross-origin approval is not allowed");
      }
    }

    const params = await readBodyParams(req);
    if (!params) return errorPage(400, "invalid_request", "invalid form body");
    const nonce = params.nonce ?? "";
    const hubTokenInput = params.hub_token ?? "";
    const decision = (params.decision ?? "").trim();
    const botNameRaw = (params.bot_name ?? "").trim();

    if (decision !== "approve" && decision !== "deny") {
      return errorPage(400, "invalid_request", "decision must be approve or deny");
    }
    const nonceHash = sha256Hex(nonce);
    const pending = db.query("SELECT * FROM mcp_oauth_authorize_requests WHERE nonce_hash = ?").get(nonceHash) as
      | {
          nonce_hash: string;
          client_id: string;
          redirect_uri: string;
          code_challenge: string;
          resource: string;
          state: string;
          scope: string;
          hub_id: string;
          expires_at: number;
          used: number;
        }
      | null;
    if (!pending || pending.used !== 0 || pending.expires_at <= atMs || pending.hub_id !== hubId) {
      return errorPage(400, "invalid_request", "approval request expired or was already used");
    }

    // Operator fast path: an api-scoped dashboard session or a verified
    // Cloudflare Access JWT already proves the operator, so the raw hub token
    // is neither shown nor required. The same-origin Origin check above, the
    // single-use nonce, PKCE and all peer-name checks still apply unchanged.
    const operatorAuthed = await isOperatorRequest(req);

    // Verify the hub token in constant time. The nonce is NOT consumed on a
    // wrong password so the human can retry the same page while it is valid.
    if (!operatorAuthed && !safeEqualStrings(hubTokenInput, hubToken)) {
      recordLoginFailure(atMs);
      if (atMs < loginBackoffUntil) {
        const retry = Math.max(1, Math.ceil((loginBackoffUntil - atMs) / 1000));
        const resp = errorPage(
          429,
          "invalid_request",
          `too many failed logins; try again in ${retry}s`,
        );
        resp.headers.set("Retry-After", String(retry));
        return resp;
      }
      const clientForRetry = getClient(pending.client_id);
      if (!clientForRetry) return errorPage(401, "access_denied", "hub token is incorrect");
      const redirectTarget = new URL(pending.redirect_uri);
      return renderAuthorizePage({
        nonce,
        clientName: clientForRetry.client_name,
        redirectHost: redirectTarget.host,
        redirectOrigin: redirectTarget.origin,
        resource: pending.resource,
        scope: pending.scope,
        botNameValue: (botNameRaw || clientForRetry.client_name).slice(0, 80),
        errorMessage: "허브 토큰이 올바르지 않습니다. 다시 입력해 주세요. / Hub token is incorrect. Please try again.",
        status: 401,
      });
    }
    resetLoginFailures();

    const client = getClient(pending.client_id);
    if (!client) return errorPage(400, "invalid_client", "client no longer exists");
    let alias = (botNameRaw || client.client_name || "MCP Client").slice(0, 80);

    // Checked ONLY after the hub token passed so unauthenticated callers cannot
    // enumerate peer names. Nonce stays unconsumed so the user can approve with
    // the suggested unique name or choose reconnect without restarting.
    const wantsReconnect = (params.connect_mode ?? "") === "reconnect" || (params.confirm_duplicate ?? "") === "1";
    if (decision === "approve") {
      const redirectTarget = new URL(pending.redirect_uri);
      const rejectPrivileged = (botNameValue: string): Response => renderAuthorizePage({
        nonce,
        clientName: client.client_name,
        redirectHost: redirectTarget.host,
        redirectOrigin: redirectTarget.origin,
        resource: pending.resource,
        scope: pending.scope,
        botNameValue,
        operatorSession: operatorAuthed,
        errorMessage: "사람·시스템·호스트 봇 이름은 OAuth 연결에 사용할 수 없습니다. 다른 봇 이름을 입력해 주세요. / Cannot bind an OAuth token to a human, system, or host peer. Choose a different bot name.",
        status: 403,
      });
      if (wantsReconnect) {
        const existingName = (params.existing_bot_name ?? "").trim();
        if (existingName) {
          if (isReservedOAuthAlias(existingName)) return rejectPrivileged(client.client_name);
          const hit = existingPeerAliasInfo(existingName);
          if (hit?.privileged) return rejectPrivileged(hit.suggested);
          alias = (hit ? hit.existing : existingName).slice(0, 80);
        }
      }
      if (isReservedOAuthAlias(alias)) {
        return rejectPrivileged(`${alias}-bot`.slice(0, 80));
      }
      const dup = existingPeerAliasInfo(alias);
      if (dup?.privileged) {
        return rejectPrivileged(dup.suggested);
      }
      if (!wantsReconnect && dup) {
        return renderAuthorizePage({
          nonce,
          clientName: client.client_name,
          redirectHost: redirectTarget.host,
          redirectOrigin: redirectTarget.origin,
          resource: pending.resource,
          scope: pending.scope,
          botNameValue: dup.suggested,
          duplicateWarning: dup,
          operatorSession: operatorAuthed,
          status: 409,
        });
      }
    }

    type Outcome =
      | { kind: "used" }
      | { kind: "deny"; redirect_uri: string; state: string }
      | { kind: "code"; redirect_uri: string; state: string; code: string };

    // Resolve/create the bound non-privileged peer exactly once, here at
    // approval time. From this point the id is immutable: the code stores it,
    // every token the code mints copies it, and /mcp only ever looks it up by
    // id (zero zombie peer resurrection, zero phantom duplicates on rename).
    let boundPeerId: string | null = null;
    if (decision === "approve" && options.resolvePeerForBinding) {
      try {
        boundPeerId = options.resolvePeerForBinding(alias);
      } catch {
        boundPeerId = null;
      }
      if (!boundPeerId) {
        return errorPage(403, "access_denied", "cannot bind an OAuth token to that peer");
      }
    }

    const outcome = db.transaction((): Outcome => {
      const consumed = db.query(
        "UPDATE mcp_oauth_authorize_requests SET used = 1 WHERE nonce_hash = ? AND used = 0 AND expires_at > ?",
      ).run(nonceHash, atMs);
      if (consumed.changes !== 1) return { kind: "used" };
      if (decision === "deny") {
        return { kind: "deny", redirect_uri: pending.redirect_uri, state: pending.state };
      }
      const code = randomToken("mcp_code");
      const codeHash = sha256Hex(code);
      db.run(
        `INSERT INTO mcp_oauth_codes
          (code_hash, client_id, redirect_uri, code_challenge, resource, scope, alias, peer_id,
           token_fingerprint, hub_id, created_at, expires_at, used_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)`,
        [
          codeHash,
          pending.client_id,
          pending.redirect_uri,
          pending.code_challenge,
          pending.resource,
          pending.scope,
          alias,
          boundPeerId,
          tokenFingerprint,
          hubId,
          atMs,
          atMs + AUTH_CODE_TTL_MS,
        ],
      );
      return { kind: "code", redirect_uri: pending.redirect_uri, state: pending.state, code };
    })();

    if (outcome.kind === "used") {
      return errorPage(400, "invalid_request", "approval request expired or was already used");
    }
    if (outcome.kind === "deny") {
      return redirectWithError(outcome.redirect_uri, outcome.state, "access_denied", "the hub owner denied the request");
    }
    return redirectWithCode(outcome.redirect_uri, outcome.state, outcome.code);
  }

  // --- token endpoint client authentication ----------------------------------
  type ClientAuthResult =
    | { ok: true; client: McpOAuthClientRow }
    | { ok: false; error: "invalid_client" | "invalid_request"; description: string };

  function authenticateClient(req: Request, params: BodyParams): ClientAuthResult {
    const authHeader = req.headers.get("Authorization") ?? "";
    const basic = parseBasicAuth(authHeader);
    if (/^Basic\s/i.test(authHeader) && !basic) {
      return { ok: false, error: "invalid_client", description: "malformed Basic authorization header" };
    }
    const bodyClientId = (params.client_id ?? "").trim();
    const bodySecret = params.client_secret ?? "";
    const clientId = basic?.id || bodyClientId;
    if (!clientId) return { ok: false, error: "invalid_client", description: "client_id is required" };
    const client = getClient(clientId);
    if (!client) return { ok: false, error: "invalid_client", description: "unknown client" };

    const method = client.token_endpoint_auth_method;
    const secretHashEqual = (secret: string): boolean => {
      if (!client.client_secret_hash) return false;
      return safeEqualStrings(sha256Hex(secret), client.client_secret_hash);
    };

    if (method === "none") {
      if (basic || (bodySecret && bodySecret.length > 0)) {
        return { ok: false, error: "invalid_client", description: "public client must not send a secret" };
      }
      return { ok: true, client };
    }
    if (method === "client_secret_basic") {
      if (!basic) return { ok: false, error: "invalid_client", description: "Basic client authentication is required" };
      if (bodyClientId && bodyClientId !== basic.id) {
        return { ok: false, error: "invalid_client", description: "client_id mismatch" };
      }
      if (!secretHashEqual(basic.secret)) {
        return { ok: false, error: "invalid_client", description: "invalid client credentials" };
      }
      return { ok: true, client };
    }
    if (method === "client_secret_post") {
      if (!bodySecret) {
        return { ok: false, error: "invalid_client", description: "client_secret is required" };
      }
      if (!secretHashEqual(bodySecret)) {
        return { ok: false, error: "invalid_client", description: "invalid client credentials" };
      }
      return { ok: true, client };
    }
    return { ok: false, error: "invalid_client", description: "unsupported client authentication method" };
  }

  function issueTokenPair(
    clientId: string,
    familyId: string,
    resource: string,
    scope: string,
    alias: string,
    atMs: number,
    opts?: { peerId?: string | null; familyExpiresAt?: number },
  ): { access_token: string; refresh_token: string; token_type: string; expires_in: number; scope: string } {
    // A family's absolute ceiling is fixed at the first code exchange and
    // preserved verbatim by every refresh rotation; both token expiries are
    // clamped to it so sliding refresh can never extend past the ceiling.
    const familyExpiresAt = typeof opts?.familyExpiresAt === "number" && Number.isFinite(opts.familyExpiresAt)
      ? Math.floor(opts.familyExpiresAt)
      : atMs + familyMaxTtlMs;
    const peerId = opts?.peerId ?? null;
    const accessExpiry = Math.min(atMs + ACCESS_TOKEN_TTL_MS, familyExpiresAt);
    const refreshExpiry = Math.min(atMs + REFRESH_TOKEN_TTL_MS, familyExpiresAt);
    const accessToken = randomToken("mcp_at");
    const refreshToken = randomToken("mcp_rt");
    db.run(
      `INSERT INTO mcp_oauth_tokens
        (token_hash, kind, family_id, client_id, resource, scope, alias, peer_id, token_fingerprint,
         hub_id, created_at, expires_at, family_expires_at, used_at, revoked_at)
       VALUES (?, 'access', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)`,
      [
        sha256Hex(accessToken),
        familyId,
        clientId,
        resource,
        scope,
        alias,
        peerId,
        tokenFingerprint,
        hubId,
        atMs,
        accessExpiry,
        familyExpiresAt,
      ],
    );
    db.run(
      `INSERT INTO mcp_oauth_tokens
        (token_hash, kind, family_id, client_id, resource, scope, alias, peer_id, token_fingerprint,
         hub_id, created_at, expires_at, family_expires_at, used_at, revoked_at)
       VALUES (?, 'refresh', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)`,
      [
        sha256Hex(refreshToken),
        familyId,
        clientId,
        resource,
        scope,
        alias,
        peerId,
        tokenFingerprint,
        hubId,
        atMs,
        refreshExpiry,
        familyExpiresAt,
      ],
    );
    db.run("UPDATE mcp_oauth_clients SET last_token_at = ? WHERE client_id = ?", [atMs, clientId]);
    return {
      access_token: accessToken,
      token_type: "Bearer",
      expires_in: Math.max(0, Math.floor((accessExpiry - atMs) / 1000)),
      refresh_token: refreshToken,
      scope,
    };
  }

  function revokeFamily(familyId: string, atMs: number): void {
    db.run(
      "UPDATE mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE family_id = ?",
      [atMs, familyId],
    );
  }

  // --- token endpoint (POST /oauth/token) ------------------------------------
  async function handleToken(req: Request, url: URL, atMs: number): Promise<Response> {
    const params = await readBodyParams(req);
    if (!params) return jsonError("invalid_request", "invalid token request body", 400, undefined, true);
    const grantType = (params.grant_type ?? "").trim();
    if (!grantType) return jsonError("invalid_request", "grant_type is required", 400, undefined, true);
    if (grantType !== "authorization_code" && grantType !== "refresh_token") {
      return jsonError("unsupported_grant_type", "unsupported grant_type", 400, undefined, true);
    }

    const auth = authenticateClient(req, params);
    if (!auth.ok) {
      const extra: Record<string, string> = {};
      if (auth.error === "invalid_client") {
        extra["WWW-Authenticate"] = 'Basic realm="peers-bridge"';
      }
      return jsonError(auth.error, auth.description, auth.error === "invalid_client" ? 401 : 400, extra, true);
    }
    const client = auth.client;
    const origin = issuerFor(req, url);
    if (!origin) return jsonError("temporarily_unavailable", "public origin is not configured", 500, undefined, true);
    const expectedResource = `${origin}/mcp`;
    const rawResource = params.resource;
    if (rawResource !== undefined && rawResource.trim() !== "") {
      const normalized = normalizeResource(rawResource);
      if (!normalized || normalized !== expectedResource) {
        return jsonError("invalid_target", "resource does not match this MCP endpoint", 400, undefined, true);
      }
    }

    if (grantType === "authorization_code") {
      const code = (params.code ?? "").trim();
      const redirectUri = params.redirect_uri ?? "";
      const codeVerifier = params.code_verifier ?? "";
      if (!code || !redirectUri || !codeVerifier) {
        return jsonError("invalid_request", "code, redirect_uri and code_verifier are required", 400, undefined, true);
      }
      const codeHash = sha256Hex(code);
      const codeRow = db.query("SELECT * FROM mcp_oauth_codes WHERE code_hash = ?").get(codeHash) as
        | {
            code_hash: string;
            client_id: string;
            redirect_uri: string;
            code_challenge: string;
            resource: string;
            scope: string;
            alias: string;
            peer_id: string | null;
            token_fingerprint: string;
            hub_id: string;
            expires_at: number;
            used_at: number | null;
          }
        | null;
      if (!codeRow) return jsonError("invalid_grant", "invalid authorization code", 400, undefined, true);
      if (codeRow.hub_id !== hubId) return jsonError("invalid_grant", "invalid authorization code", 400, undefined, true);
      // Fail closed on codes without an immutable peer binding (blocker 2):
      // legacy rows migrated in without peer_id, or a deployment without a
      // peer-binding resolver. The exchange refuses to mint tokens that can
      // never prove their sender; the connector must re-approve.
      if (codeRow.peer_id === null || codeRow.peer_id === undefined || String(codeRow.peer_id).trim() === "") {
        return jsonError("invalid_grant", "authorization code has no bound peer; re-approve the connection", 400, undefined, true);
      }
      if (!fingerprintOk(codeRow.token_fingerprint)) {
        return jsonError("invalid_grant", "authorization code is no longer valid", 400, undefined, true);
      }
      if (codeRow.expires_at <= atMs || codeRow.used_at !== null) {
        return jsonError("invalid_grant", "authorization code expired or already used", 400, undefined, true);
      }
      if (codeRow.client_id !== client.client_id) {
        return jsonError("invalid_grant", "authorization code belongs to another client", 400, undefined, true);
      }
      if (codeRow.redirect_uri !== redirectUri) {
        return jsonError("invalid_grant", "redirect_uri mismatch", 400, undefined, true);
      }
      if (codeRow.resource !== expectedResource) {
        return jsonError("invalid_target", "authorization code is bound to another resource", 400, undefined, true);
      }
      if (!pkceS256Matches(codeVerifier, codeRow.code_challenge)) {
        return jsonError("invalid_grant", "PKCE verification failed", 400, undefined, true);
      }

      type CodeOutcome = { ok: false; error: string } | { ok: true; tokens: Record<string, unknown> };
      const outcome = db.transaction((): CodeOutcome => {
        const consumed = db.query(
          "UPDATE mcp_oauth_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?",
        ).run(atMs, codeHash, atMs);
        if (consumed.changes !== 1) return { ok: false, error: "invalid_grant" };
        const familyId = randomToken("mcp_family");
        const tokens = issueTokenPair(
          codeRow.client_id,
          familyId,
          codeRow.resource,
          normalizeScope(codeRow.scope),
          codeRow.alias,
          atMs,
          { peerId: codeRow.peer_id ?? null },
        );
        return { ok: true, tokens };
      })();
      if (!outcome.ok) {
        return jsonError(outcome.error, "authorization code expired or already used", 400, undefined, true);
      }
      return new Response(JSON.stringify(outcome.tokens), { status: 200, headers: metaBaseHeaders(true) });
    }

    // grant_type === refresh_token
    const refreshToken = (params.refresh_token ?? "").trim();
    if (!refreshToken) return jsonError("invalid_request", "refresh_token is required", 400, undefined, true);
    const refreshHash = sha256Hex(refreshToken);

    type RefreshOutcome =
      | { ok: false; error: string; family_expired?: boolean }
      | { ok: true; tokens: Record<string, unknown> };
    const outcome = db.transaction((): RefreshOutcome => {
      const row = db.query("SELECT * FROM mcp_oauth_tokens WHERE token_hash = ?").get(refreshHash) as McpOAuthTokenRow | null;
      if (!row) return { ok: false, error: "invalid_grant" };
      if (row.kind !== "refresh" || row.hub_id !== hubId) return { ok: false, error: "invalid_grant" };
      if (!fingerprintOk(row.token_fingerprint)) return { ok: false, error: "invalid_grant" };
      if (row.client_id !== client.client_id) return { ok: false, error: "invalid_grant" };
      // Fail closed on legacy rows without an immutable peer binding (blocker
      // 2): refresh must never re-attach a token to whatever peer happens to
      // own the alias today. The migration revoked these rows; even a row that
      // lost its binding afterwards stays unusable.
      if (row.peer_id === null || row.peer_id === undefined || String(row.peer_id).trim() === "") {
        return { ok: false, error: "invalid_grant" };
      }
      if (row.used_at !== null) {
        // Replay of an already-rotated refresh token: revoke the whole family.
        revokeFamily(row.family_id, atMs);
        return { ok: false, error: "invalid_grant" };
      }
      if (row.revoked_at !== null || row.expires_at <= atMs) {
        return { ok: false, error: "invalid_grant" };
      }
      if (row.resource !== expectedResource) {
        return { ok: false, error: "invalid_target" };
      }
      // Absolute family ceiling: the first code exchange fixed it, every
      // rotation preserves it verbatim, and past it the whole family dies —
      // sliding refresh can never extend beyond the hard cap.
      const familyExpiresAt = typeof row.family_expires_at === "number" && row.family_expires_at !== null
        ? Number(row.family_expires_at)
        : Number(row.created_at) + familyMaxTtlMs;
      if (atMs >= familyExpiresAt) {
        revokeFamily(row.family_id, atMs);
        return { ok: false, error: "invalid_grant", family_expired: true };
      }
      const rotated = db.query(
        `UPDATE mcp_oauth_tokens SET used_at = ?
         WHERE token_hash = ? AND used_at IS NULL AND revoked_at IS NULL AND expires_at > ?`,
      ).run(atMs, refreshHash, atMs);
      if (rotated.changes !== 1) {
        revokeFamily(row.family_id, atMs);
        return { ok: false, error: "invalid_grant" };
      }
      const tokens = issueTokenPair(
        row.client_id,
        row.family_id,
        row.resource,
        normalizeScope(row.scope),
        row.alias,
        atMs,
        { peerId: row.peer_id ?? null, familyExpiresAt },
      );
      return { ok: true, tokens };
    })();
    if (!outcome.ok) {
      const status = outcome.error === "invalid_target" ? 400 : 400;
      return jsonError(
        outcome.error,
        outcome.error === "invalid_target"
          ? "refresh token is bound to another resource"
          : outcome.family_expired
            ? "token family reached its absolute expiry ceiling"
            : "refresh token invalid, expired, revoked, or already rotated",
        status,
        undefined,
        true,
      );
    }
    return new Response(JSON.stringify(outcome.tokens), { status: 200, headers: metaBaseHeaders(true) });
  }

  // --- revocation endpoint (POST /oauth/revoke) ------------------------------
  async function handleRevoke(req: Request, url: URL, atMs: number): Promise<Response> {
    const params = await readBodyParams(req);
    if (!params) return jsonError("invalid_request", "invalid revocation request body", 400, undefined, true);
    const token = (params.token ?? "").trim();
    if (!token) return jsonError("invalid_request", "token is required", 400, undefined, true);

    // If the caller supplied client credentials, validate them. Possession of
    // the bearer token itself is sufficient to revoke it (RFC 7009 public case).
    const hasAuth = Boolean(
      (req.headers.get("Authorization") ?? "").trim() ||
      (params.client_id ?? "").trim() ||
      (params.client_secret ?? "").trim(),
    );
    let authClientId = "";
    if (hasAuth) {
      const auth = authenticateClient(req, params);
      if (!auth.ok) return jsonError(auth.error, auth.description, 401, undefined, true);
      authClientId = auth.client.client_id;
    }

    const tokenHash = sha256Hex(token);
    const row = db.query("SELECT * FROM mcp_oauth_tokens WHERE token_hash = ?").get(tokenHash) as McpOAuthTokenRow | null;
    if (row && row.hub_id === hubId && (!authClientId || authClientId === row.client_id)) {
      db.transaction(() => {
        if (row.kind === "refresh") {
          revokeFamily(row.family_id, atMs);
        } else {
          db.run(
            "UPDATE mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE token_hash = ?",
            [atMs, tokenHash],
          );
        }
      })();
    }
    return new Response(null, { status: 200, headers: { ...noStoreHeaders(), ...corsHeaders("POST, OPTIONS") } });
  }

  // --- public route dispatcher ----------------------------------------------
  function metadataForProtectedResource(req: Request, url: URL): Response {
    const origin = issuerFor(req, url);
    if (!origin) return jsonError("temporarily_unavailable", "public origin is not configured", 500, undefined, true);
    return new Response(
      JSON.stringify({
        resource: `${origin}/mcp`,
        authorization_servers: [origin],
        bearer_methods_supported: ["header"],
        scopes_supported: ["mcp", "offline_access"],
      }),
      { status: 200, headers: metaBaseHeaders(true) },
    );
  }

  function metadataForAuthServer(req: Request, url: URL): Response {
    const origin = issuerFor(req, url);
    if (!origin) return jsonError("temporarily_unavailable", "public origin is not configured", 500, undefined, true);
    return new Response(
      JSON.stringify({
        issuer: origin,
        authorization_endpoint: `${origin}/oauth/authorize`,
        token_endpoint: `${origin}/oauth/token`,
        registration_endpoint: `${origin}/register`,
        revocation_endpoint: `${origin}/oauth/revoke`,
        response_types_supported: ["code"],
        grant_types_supported: ["authorization_code", "refresh_token"],
        code_challenge_methods_supported: ["S256"],
        token_endpoint_auth_methods_supported: ["none", "client_secret_post", "client_secret_basic"],
        scopes_supported: ["mcp", "offline_access"],
      }),
      { status: 200, headers: metaBaseHeaders(true) },
    );
  }

  function methodNotAllowed(allow: string, cors: boolean): Response {
    return new Response(JSON.stringify({ error: "method_not_allowed" }), {
      status: 405,
      headers: {
        "Content-Type": "application/json",
        "Allow": allow,
        ...noStoreHeaders(),
        ...(cors ? corsHeaders(allow) : {}),
      },
    });
  }

  // --- operator session listing & revocation (G2 PR-A item 4) ----------------
  /** Active/recent OAuth families. Never returns raw tokens or token hashes. */
  function listSessions(limit = 200): McpOAuthSessionSummary[] {
    const at = now();
    const safeLimit = Number.isFinite(limit) && limit > 0 ? Math.min(Math.floor(limit), 500) : 200;
    const rows = db
      .query(
        `SELECT family_id, client_id, MAX(alias) AS alias, MAX(peer_id) AS peer_id, MAX(scope) AS scope,
                MIN(created_at) AS created_at, MAX(expires_at) AS expires_at,
                MAX(family_expires_at) AS family_expires_at, MIN(revoked_at) AS revoked_at,
                SUM(CASE WHEN kind = 'access' AND revoked_at IS NULL AND used_at IS NULL AND expires_at > ?
                         THEN 1 ELSE 0 END) AS active_access_count,
                SUM(CASE WHEN kind = 'refresh' AND revoked_at IS NULL AND used_at IS NULL AND expires_at > ?
                         THEN 1 ELSE 0 END) AS active_refresh_count
         FROM mcp_oauth_tokens
         WHERE hub_id = ?
         GROUP BY family_id
         ORDER BY created_at DESC
         LIMIT ?`,
      )
      .all(at, at, hubId, safeLimit) as Array<{
        family_id: string;
        client_id: string;
        alias: string | null;
        peer_id: string | null;
        scope: string | null;
        created_at: number | null;
        expires_at: number | null;
        family_expires_at: number | null;
        revoked_at: number | null;
        active_access_count: number | null;
        active_refresh_count: number | null;
      }>;
    const clientNames = new Map<string, string | null>();
    for (const row of rows) {
      if (!clientNames.has(row.client_id)) {
        clientNames.set(row.client_id, getClient(row.client_id)?.client_name ?? null);
      }
    }
    return rows.map((row) => ({
      family_id: row.family_id,
      client_id: row.client_id,
      client_name: clientNames.get(row.client_id) ?? null,
      peer_id: row.peer_id ?? null,
      alias: row.alias ?? "",
      scope: row.scope ?? "mcp",
      created_at: Number(row.created_at ?? 0),
      expires_at: Number(row.expires_at ?? 0),
      family_expires_at: row.family_expires_at === null || row.family_expires_at === undefined
        ? null
        : Number(row.family_expires_at),
      revoked_at: row.revoked_at === null || row.revoked_at === undefined ? null : Number(row.revoked_at),
      active_access_count: Number(row.active_access_count ?? 0),
      active_refresh_count: Number(row.active_refresh_count ?? 0),
    }));
  }

  /** Immediately revoke every active token in a family (operator action). */
  function revokeFamilyForOperator(familyId: string, atMs?: number): { family_id: string; revoked_count: number } {
    const at = atMs ?? now();
    if (!familyId || !familyId.trim()) return { family_id: familyId, revoked_count: 0 };
    const updated = db
      .query("UPDATE mcp_oauth_tokens SET revoked_at = ? WHERE hub_id = ? AND family_id = ? AND revoked_at IS NULL")
      .run(at, hubId, familyId);
    return { family_id: familyId, revoked_count: Number(updated.changes ?? 0) };
  }

  /**
   * Peer-scoped fail-closed revocation: revokes EVERY active token across ALL
   * OAuth families bound to `peer_id` (`mcp_oauth_tokens.revoked_at`), AND
   * marks every unused (`used_at IS NULL`) authorization code bound to the
   * peer as used so it can never be exchanged later. Already-exchanged codes
   * need no touch here: single-use `used_at` plus TTL enforcement on
   * `/oauth/token` keep them dead, and every token they minted is revoked by
   * the first UPDATE. Scope vs. the other revocation paths: this is the whole
   * footprint of ONE peer (deletePeerCascade, operator
   * `POST /api/mcp/oauth/peers/:id/revoke`); `revokeFamilyForOperator` kills
   * one family regardless of peer; RFC 7009 `POST /oauth/revoke` kills the
   * presented token (and its family when it is a refresh token).
   * Called from `deletePeerCascade` so deleting an OAuth bot kills its whole
   * OAuth footprint at once: `401` on the next `/mcp` call, `invalid_grant` on
   * refresh and on any not-yet-exchanged code.
   */
  function revokeAllForPeer(peerId: string, atMs?: number): number {
    const at = atMs ?? now();
    const id = (peerId ?? "").trim();
    if (!id) return 0;
    // No wrapping db.transaction here: deletePeerCascade already runs this
    // inside its own transaction, and each UPDATE is atomic on its own.
    const tokens = db
      .query("UPDATE mcp_oauth_tokens SET revoked_at = ? WHERE hub_id = ? AND peer_id = ? AND revoked_at IS NULL")
      .run(at, hubId, id);
    const codes = db
      .query("UPDATE mcp_oauth_codes SET used_at = ? WHERE hub_id = ? AND peer_id = ? AND used_at IS NULL")
      .run(at, hubId, id);
    return Number(tokens.changes ?? 0) + Number(codes.changes ?? 0);
  }

  function handlePublicRoute(req: Request, rawPath: string, method: string, url: URL): Promise<Response> | Response | null {
    if (!PUBLIC_PATHS.has(rawPath)) return null;
    const atMs = now();
    const upperMethod = method.toUpperCase();

    if (upperMethod === "OPTIONS" && CORS_PATHS.has(rawPath)) {
      const allow = PROTECTED_RESOURCE_PATHS.has(rawPath) || AUTH_SERVER_META_PATHS.has(rawPath)
        ? "GET, OPTIONS"
        : "POST, OPTIONS";
      return new Response(null, { status: 204, headers: corsHeaders(allow) });
    }

    if (PROTECTED_RESOURCE_PATHS.has(rawPath)) {
      if (upperMethod !== "GET") return methodNotAllowed("GET, OPTIONS", true);
      return metadataForProtectedResource(req, url);
    }
    if (AUTH_SERVER_META_PATHS.has(rawPath)) {
      if (upperMethod !== "GET") return methodNotAllowed("GET, OPTIONS", true);
      return metadataForAuthServer(req, url);
    }
    if (rawPath === "/register") {
      if (upperMethod !== "POST") return methodNotAllowed("POST, OPTIONS", true);
      return handleRegister(req, url, atMs);
    }
    if (rawPath === "/oauth/authorize") {
      if (upperMethod === "GET") return handleAuthorizeGet(req, url, atMs);
      if (upperMethod === "POST") return handleAuthorizePost(req, url, atMs);
      return methodNotAllowed("GET, POST", false);
    }
    if (rawPath === "/oauth/token") {
      if (upperMethod !== "POST") return methodNotAllowed("POST, OPTIONS", true);
      return handleToken(req, url, atMs);
    }
    if (rawPath === "/oauth/revoke") {
      if (upperMethod !== "POST") return methodNotAllowed("POST, OPTIONS", true);
      return handleRevoke(req, url, atMs);
    }
    return null;
  }

  return {
    enabled: true,
    handlePublicRoute,
    canonicalOrigin,
    canonicalResource,
    resourceMetadataUrl,
    wwwAuthenticate,
    bearerToken,
    validAccessToken,
    accessInfoForRequest,
    cleanup,
    startCleanup,
    listSessions,
    revokeFamilyForOperator,
    revokeAllForPeer,
  };
}
