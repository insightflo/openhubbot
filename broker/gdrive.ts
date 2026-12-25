/**
 * Read-only Google Drive integration (PR 1: broker layer).
 *
 * Security & architecture:
 * - OAuth2 Authorization Code + PKCE (S256), access_type=offline, prompt=consent
 * - Scope: https://www.googleapis.com/auth/drive.readonly openid email
 * - Refresh token stored ONLY encrypted in broker/vault.ts (AES-256-GCM) with
 *   allow_proxy=false, allow_lease=false, allowed_bots=[]
 * - Access token kept strictly in memory with single-flight refresh (60s lead)
 * - OAuth state stored as SHA-256 hash in SQLite, 10-min TTL, single-use atomic
 *   consume (DELETE ... RETURNING)
 * - Host pinning: https://oauth2.googleapis.com & https://www.googleapis.com
 *   only (injectable overrides strictly for unit tests, never via env vars)
 * - Redirects rejected (redirect: "error")
 * - scope_mode: 'unset' | 'all' | 'folders'; server-side ancestor validation on
 *   both search and content reads
 */

import type { Database } from "bun:sqlite";
import { createHash, randomBytes } from "node:crypto";
import {
  GDRIVE_CONTENT_NOTICE,
  ZipGuardError,
  classifyDriveFile,
  extractDriveContent,
} from "./gdrive_extract";
import {
  GDRIVE_DRIVE_FILE_SCOPE,
  GDRIVE_RELAY_APP_PROP_KEY,
  GdriveRelayHttpError,
  createGdriveRelayModule,
  hasGoogleOAuthScope,
  isRelayScopeEnabled,
} from "./gdrive_relay";
import { VaultHttpError, type VaultModule } from "./vault";

// --- Constants ---------------------------------------------------------------

export const GDRIVE_CLIENT_ID_ENV = "GOOGLE_DRIVE_CLIENT_ID";
export const GDRIVE_CLIENT_SECRET_ENV = "GOOGLE_DRIVE_CLIENT_SECRET";
export const GDRIVE_REDIRECT_URI_ENV = "GOOGLE_DRIVE_REDIRECT_URI";

export const GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly openid email";
export const GDRIVE_SCOPE_WITH_RELAY = `https://www.googleapis.com/auth/drive.readonly ${GDRIVE_DRIVE_FILE_SCOPE} openid email`;
export const GDRIVE_VAULT_ENTRY_NAME = "gdrive-refresh-token";

export const GDRIVE_DEFAULT_AUTH_ORIGIN = "https://accounts.google.com";
export const GDRIVE_DEFAULT_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth";
export const GDRIVE_DEFAULT_OAUTH_ORIGIN = "https://oauth2.googleapis.com";
export const GDRIVE_DEFAULT_API_ORIGIN = "https://www.googleapis.com";

export const GDRIVE_OAUTH_STATE_TTL_MS = 10 * 60_000;
export const GDRIVE_TOKEN_REFRESH_LEAD_MS = 60_000;
export const GDRIVE_HTTP_TIMEOUT_MS = 15_000;
export const GDRIVE_OAUTH_TIMEOUT_MS = 10_000;
export const GDRIVE_REVOKE_TIMEOUT_MS = 5_000;

export const GDRIVE_MAX_ALLOWED_FOLDERS = 50;
export const GDRIVE_MAX_ANCESTOR_DEPTH = 10;
export const GDRIVE_MAX_ANCESTOR_LOOKUPS = 30;
export const GDRIVE_FOLDER_MIME = "application/vnd.google-apps.folder";

export const GDRIVE_OAUTH_TESTING_WARNING =
  "개인 Google 계정의 OAuth 앱이 'Testing(테스트)' 모드이면 refresh_token이 7일 후 만료됩니다. 장기 사용을 위해 GCP 콘솔 OAuth 동의 화면에서 게시 상태를 'In production(프로덕션)'으로 전환하는 것을 권장합니다.";

const GDRIVE_ID_RE = /^[A-Za-z0-9_-]{10,128}$/;

export type GdriveScopeMode = "unset" | "all" | "folders";

// --- Types -------------------------------------------------------------------

interface GdriveConnectionRow {
  hub_id: string;
  connected_email: string | null;
  scope: string;
  scope_mode: string;
  allowed_folder_ids_json: string;
  relay_enabled: number;
  relay_folder_id: string | null;
  relay_folder_name: string | null;
  vault_entry_name: string;
  connected_at: string | null;
  updated_at: string;
}

interface DriveFileMeta {
  id: string;
  name: string;
  mimeType: string;
  size: number | null;
  modifiedTime: string | null;
  webViewLink: string | null;
  parents: string[];
  trashed: boolean;
}

class GdriveHttpError extends Error {
  status: number;
  code: string;
  extra?: Record<string, unknown>;

  constructor(status: number, code: string, message = code, extra?: Record<string, unknown>) {
    super(message);
    this.name = "GdriveHttpError";
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
}

export interface GdriveModuleDeps {
  db: Database;
  hubId?: string;
  vault: VaultModule;
  env?: Record<string, string | undefined>;
  now?: () => Date;
  isHubAuthenticated: (req: Request) => boolean;
  isBotPeerTokenCaller: (req: Request) => boolean;
  verifyCloudflareAccess?: (req: Request) => Promise<string | null>;
  hubToken?: string;
  isHubToken?: (candidate: string) => boolean;
  inferPublicOrigin: (req: Request, url: URL) => string;
  /** Test-only endpoint overrides (never sourced from env vars). */
  authUrl?: string;
  oauthOrigin?: string;
  apiOrigin?: string;
  allowInsecureTestOrigins?: boolean;
  commandExists?: (cmd: string) => string | null;
}

// --- Pure helpers ------------------------------------------------------------

function sha256Hex(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

function sha256Base64Url(value: string): string {
  return createHash("sha256").update(value, "ascii").digest("base64url");
}

export function validateDriveId(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  return GDRIVE_ID_RE.test(raw) ? raw : null;
}

export function escapeDriveQueryLiteral(raw: string): string {
  return raw
    .replace(/[\x00-\x1f\x7f]/g, " ")
    .replace(/\\/g, "\\\\")
    .replace(/'/g, "\\'");
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function jsonNoStore(body: Record<string, unknown>, status = 200): Response {
  const res = Response.json(body, { status });
  res.headers.set("Cache-Control", "no-store");
  return res;
}

function htmlNoStore(html: string, status = 200): Response {
  return new Response(html, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "Referrer-Policy": "no-referrer",
      "X-Content-Type-Options": "nosniff",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    },
  });
}

function bearerTokenFromRequest(req: Request): string {
  const auth = req.headers.get("Authorization") ?? "";
  return auth.startsWith("Bearer ") ? auth.slice(7) : "";
}

function normalizeScopeMode(raw: unknown): GdriveScopeMode {
  if (raw === "all" || raw === "folders") return raw;
  return "unset";
}

function parseFolderIdList(json: string): string[] {
  try {
    const parsed: unknown = JSON.parse(json || "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is string => typeof item === "string" && GDRIVE_ID_RE.test(item));
  } catch {
    return [];
  }
}

function normalizeDriveFileMeta(raw: Record<string, unknown>): DriveFileMeta | null {
  const id = typeof raw.id === "string" ? raw.id : "";
  if (!id) return null;
  const sizeRaw = raw.size;
  const sizeNum = typeof sizeRaw === "string"
    ? Number.parseInt(sizeRaw, 10)
    : typeof sizeRaw === "number"
      ? sizeRaw
      : NaN;
  const parents = Array.isArray(raw.parents)
    ? raw.parents.filter((p): p is string => typeof p === "string")
    : [];
  return {
    id,
    name: typeof raw.name === "string" ? raw.name : "",
    mimeType: typeof raw.mimeType === "string" ? raw.mimeType : "application/octet-stream",
    size: Number.isFinite(sizeNum) && sizeNum >= 0 ? sizeNum : null,
    modifiedTime: typeof raw.modifiedTime === "string" ? raw.modifiedTime : null,
    webViewLink: typeof raw.webViewLink === "string" ? raw.webViewLink : null,
    parents,
    trashed: raw.trashed === true,
  };
}

function publicDriveFile(meta: DriveFileMeta): Record<string, unknown> {
  return {
    id: meta.id,
    name: meta.name,
    mime_type: meta.mimeType,
    size: meta.size,
    modified_time: meta.modifiedTime,
    parents: meta.parents,
    web_view_link: meta.webViewLink,
  };
}

function decodeJwtEmail(idToken: unknown): string | null {
  if (typeof idToken !== "string") return null;
  const parts = idToken.split(".");
  if (parts.length !== 3) return null;
  try {
    const payload = JSON.parse(Buffer.from(parts[1]!, "base64url").toString("utf8")) as Record<string, unknown>;
    return typeof payload.email === "string" && payload.email.trim() ? payload.email.trim() : null;
  } catch {
    return null;
  }
}

async function readBoundedBytes(res: Response, maxBytes: number): Promise<Buffer> {
  const lenHeader = res.headers.get("content-length");
  if (lenHeader) {
    const declared = Number.parseInt(lenHeader, 10);
    if (Number.isFinite(declared) && declared > maxBytes) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveHttpError(413, "file_too_large", `Response exceeds max allowed size (${maxBytes} bytes)`);
    }
  }
  if (!res.body) return Buffer.alloc(0);
  const reader = res.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.length === 0) continue;
      total += value.length;
      if (total > maxBytes) {
        try { await reader.cancel(); } catch { /* best effort */ }
        throw new GdriveHttpError(413, "file_too_large", `Response exceeds max allowed size (${maxBytes} bytes)`);
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  return Buffer.concat(chunks);
}

// --- Schema ------------------------------------------------------------------

export function ensureGdriveSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS gdrive_connections (
      hub_id TEXT PRIMARY KEY DEFAULT 'default',
      connected_email TEXT,
      scope TEXT NOT NULL DEFAULT '',
      scope_mode TEXT NOT NULL DEFAULT 'unset',
      allowed_folder_ids_json TEXT NOT NULL DEFAULT '[]',
      relay_enabled INTEGER NOT NULL DEFAULT 0,
      relay_folder_id TEXT,
      relay_folder_name TEXT,
      vault_entry_name TEXT NOT NULL DEFAULT 'gdrive-refresh-token',
      connected_at TEXT,
      updated_at TEXT NOT NULL
    )
  `);
  // Additive migration for pre-PR-1.5 databases.
  const existingCols = new Set(
    (db.query("PRAGMA table_info(gdrive_connections)").all() as Array<{ name: string }>).map((row) => row.name),
  );
  if (!existingCols.has("relay_enabled")) {
    db.run("ALTER TABLE gdrive_connections ADD COLUMN relay_enabled INTEGER NOT NULL DEFAULT 0");
  }
  if (!existingCols.has("relay_folder_id")) {
    db.run("ALTER TABLE gdrive_connections ADD COLUMN relay_folder_id TEXT");
  }
  if (!existingCols.has("relay_folder_name")) {
    db.run("ALTER TABLE gdrive_connections ADD COLUMN relay_folder_name TEXT");
  }
  db.run(`
    CREATE TABLE IF NOT EXISTS gdrive_oauth_states (
      state_hash TEXT PRIMARY KEY,
      hub_id TEXT NOT NULL DEFAULT 'default',
      code_verifier TEXT NOT NULL,
      redirect_uri TEXT NOT NULL,
      created_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      used_at TEXT
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_gdrive_oauth_states_hub ON gdrive_oauth_states(hub_id, expires_at)");
}

// --- Module ------------------------------------------------------------------

export function createGdriveModule(deps: GdriveModuleDeps) {
  const { db, vault } = deps;
  const hubId = deps.hubId ?? "default";
  const env = deps.env ?? process.env;
  const nowFn = deps.now ?? (() => new Date());

  const allowTestOrigins = deps.allowInsecureTestOrigins === true;
  const oauthOrigin = (deps.oauthOrigin ?? GDRIVE_DEFAULT_OAUTH_ORIGIN).replace(/\/+$/, "");
  const apiOrigin = (deps.apiOrigin ?? GDRIVE_DEFAULT_API_ORIGIN).replace(/\/+$/, "");
  const authEndpoint = deps.authUrl ?? GDRIVE_DEFAULT_AUTH_URL;

  function validateOriginOrThrow(originStr: string, defaultOrigin: string, label: string): string {
    let parsed: URL;
    try {
      parsed = new URL(originStr);
    } catch {
      throw new Error(`Invalid Google Drive ${label} origin`);
    }
    if (parsed.username || parsed.password) {
      throw new Error(`Google Drive ${label} origin must not contain credentials`);
    }
    if (!allowTestOrigins && parsed.origin !== defaultOrigin) {
      throw new Error(`Google Drive ${label} origin must be ${defaultOrigin}`);
    }
    if (allowTestOrigins && parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      throw new Error(`Google Drive ${label} origin must be http or https`);
    }
    return parsed.origin;
  }

  const pinnedOauthOrigin = validateOriginOrThrow(oauthOrigin, GDRIVE_DEFAULT_OAUTH_ORIGIN, "oauth");
  const pinnedApiOrigin = validateOriginOrThrow(apiOrigin, GDRIVE_DEFAULT_API_ORIGIN, "api");
  validateOriginOrThrow(authEndpoint, GDRIVE_DEFAULT_AUTH_ORIGIN, "auth");

  ensureGdriveSchema(db);

  // In-memory access token cache (never persisted to SQLite).
  let cachedAccessToken: { token: string; expiresAtMs: number } | null = null;
  let refreshInFlight: Promise<string> | null = null;
  let cacheEpoch = 0;

  function now(): Date {
    return nowFn();
  }

  function nowIso(): string {
    return nowFn().toISOString();
  }

  function getOAuthCredentials(): { clientId: string; clientSecret: string } | null {
    const clientId = (env[GDRIVE_CLIENT_ID_ENV] ?? "").trim();
    const clientSecret = (env[GDRIVE_CLIENT_SECRET_ENV] ?? "").trim();
    if (!clientId || !clientSecret) return null;
    return { clientId, clientSecret };
  }

  function validateExplicitRedirectUri(raw: string): string {
    let parsed: URL;
    try {
      parsed = new URL(raw);
    } catch {
      throw new GdriveHttpError(500, "invalid_redirect_uri", "GOOGLE_DRIVE_REDIRECT_URI is not a valid URL");
    }
    if (parsed.username || parsed.password || parsed.hash) {
      throw new GdriveHttpError(500, "invalid_redirect_uri", "GOOGLE_DRIVE_REDIRECT_URI must not contain credentials or fragments");
    }
    const host = parsed.hostname.toLowerCase();
    const isLoopback = host === "localhost" || host === "127.0.0.1" || host === "[::1]";
    if (parsed.protocol !== "https:" && !(parsed.protocol === "http:" && isLoopback)) {
      throw new GdriveHttpError(500, "invalid_redirect_uri", "GOOGLE_DRIVE_REDIRECT_URI must use https (or http on loopback)");
    }
    return parsed.toString();
  }

  function resolveRedirectUri(req: Request, url: URL): string {
    const explicit = (env[GDRIVE_REDIRECT_URI_ENV] ?? "").trim();
    if (explicit) return validateExplicitRedirectUri(explicit);
    // Strip Origin header so a client-supplied Origin cannot poison redirect_uri.
    const headers = new Headers(req.headers);
    headers.delete("Origin");
    const sanitizedReq = new Request(req.url, { method: req.method, headers });
    return `${deps.inferPublicOrigin(sanitizedReq, url).replace(/\/+$/, "")}/api/integrations/gdrive/oauth/callback`;
  }

  function getConnection(): GdriveConnectionRow | null {
    return db.query("SELECT * FROM gdrive_connections WHERE hub_id = ?").get(hubId) as GdriveConnectionRow | null;
  }

  function clearAccessTokenCache(): void {
    cacheEpoch += 1;
    cachedAccessToken = null;
    refreshInFlight = null;
  }

  async function isOperatorAuthorized(req: Request): Promise<boolean> {
    if (deps.isHubAuthenticated(req)) return true;
    const hubToken = deps.hubToken ?? "";
    if (hubToken.length > 0 && deps.isHubToken && deps.isHubToken(bearerTokenFromRequest(req))) {
      return true;
    }
    if (deps.verifyCloudflareAccess && await deps.verifyCloudflareAccess(req)) {
      return true;
    }
    return false;
  }

  function assertPinnedUrl(rawUrl: string, allowedOrigin: string): URL {
    let parsed: URL;
    try {
      parsed = new URL(rawUrl);
    } catch {
      throw new GdriveHttpError(500, "invalid_upstream_url", "Invalid upstream URL");
    }
    if (parsed.username || parsed.password || parsed.hash || parsed.origin !== allowedOrigin) {
      throw new GdriveHttpError(500, "upstream_host_blocked", "Blocked non-pinned Google upstream origin");
    }
    return parsed;
  }

  async function pinnedFetch(
    rawUrl: string,
    allowedOrigin: string,
    init: RequestInit,
    timeoutMs = GDRIVE_HTTP_TIMEOUT_MS,
  ): Promise<Response> {
    const target = assertPinnedUrl(rawUrl, allowedOrigin);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(target.toString(), {
        ...init,
        redirect: "error",
        signal: controller.signal,
      });
      if (res.status >= 300 && res.status < 400) {
        try { await res.body?.cancel(); } catch { /* best effort */ }
        throw new GdriveHttpError(502, "upstream_redirect_blocked", "Unexpected redirect from Google API");
      }
      return res;
    } catch (error) {
      if (error instanceof GdriveHttpError) throw error;
      if (error instanceof Error && error.name === "AbortError") {
        throw new GdriveHttpError(504, "upstream_timeout", "Google API request timed out");
      }
      if (error instanceof Error && /redirect/i.test(error.message)) {
        throw new GdriveHttpError(502, "upstream_redirect_blocked", "Unexpected redirect from Google API");
      }
      throw new GdriveHttpError(502, "upstream_fetch_failed", "Failed to reach Google API");
    } finally {
      clearTimeout(timer);
    }
  }

  function vaultEntryNameForHub(): string {
    return GDRIVE_VAULT_ENTRY_NAME;
  }

  function upsertRefreshTokenInVault(refreshToken: string): { entryName: string; created: boolean; previousValue: string | null } {
    const entryName = vaultEntryNameForHub();
    const existing = vault.getInternalEntryByName(entryName);
    if (existing) {
      let previousValue: string | null = null;
      try {
        previousValue = vault.readInternalEntryValue(entryName)?.value ?? null;
      } catch {
        previousValue = null;
      }
      vault.patchEntry(
        existing.id,
        {
          value: refreshToken,
          service_hint: "oauth2.googleapis.com",
          allow_subdomains: false,
          allow_proxy: false,
          allow_lease: false,
          allowed_bots: [],
        },
        { internal: true },
      );
      return { entryName, created: false, previousValue };
    }
    vault.insertEntry({
      name: entryName,
      label: "Google Drive Refresh Token",
      kind: "token",
      service_hint: "oauth2.googleapis.com",
      allow_subdomains: false,
      allow_proxy: false,
      allow_lease: false,
      allowed_bots: [],
      value: refreshToken,
      created_by: "gdrive-oauth",
    });
    return { entryName, created: true, previousValue: null };
  }

  function readRefreshTokenFromVault(entryName: string): string | null {
    const entry = vault.readInternalEntryValue(entryName);
    return entry?.value ?? null;
  }

  function deleteRefreshTokenFromVault(entryName: string): void {
    const existing = vault.getInternalEntryByName(entryName);
    if (!existing) return;
    vault.deleteEntry(existing.id);
  }

  async function refreshAccessToken(expectedEpoch: number): Promise<string> {
    const creds = getOAuthCredentials();
    if (!creds) throw new GdriveHttpError(503, "gdrive_not_configured", "Google Drive OAuth is not configured");
    const conn = getConnection();
    if (!conn) throw new GdriveHttpError(409, "gdrive_not_connected", "Google Drive is not connected");

    let refreshToken: string | null;
    try {
      refreshToken = readRefreshTokenFromVault(conn.vault_entry_name || GDRIVE_VAULT_ENTRY_NAME);
    } catch (error) {
      if (error instanceof VaultHttpError) {
        throw new GdriveHttpError(error.status, error.code, error.message);
      }
      throw error;
    }
    if (!refreshToken) {
      throw new GdriveHttpError(409, "gdrive_not_connected", "Google Drive refresh token is missing");
    }

    const body = new URLSearchParams({
      client_id: creds.clientId,
      client_secret: creds.clientSecret,
      refresh_token: refreshToken,
      grant_type: "refresh_token",
    });
    const res = await pinnedFetch(
      `${pinnedOauthOrigin}/token`,
      pinnedOauthOrigin,
      {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
        body: body.toString(),
      },
      GDRIVE_OAUTH_TIMEOUT_MS,
    );
    const rawBuf = await readBoundedBytes(res, 64 * 1024);
    let data: Record<string, unknown> = {};
    try {
      data = JSON.parse(rawBuf.toString("utf8")) as Record<string, unknown>;
    } catch {
      data = {};
    }
    if (!res.ok) {
      const oauthErr = typeof data.error === "string" ? data.error : "";
      if (res.status === 400 || res.status === 401 || oauthErr === "invalid_grant") {
        clearAccessTokenCache();
        throw new GdriveHttpError(
          401,
          "gdrive_reauth_required",
          "Google Drive authorization expired or was revoked. Please reconnect.",
        );
      }
      throw new GdriveHttpError(502, "gdrive_token_refresh_failed", "Failed to refresh Google Drive access token");
    }

    const accessToken = typeof data.access_token === "string" ? data.access_token : "";
    if (!accessToken) {
      throw new GdriveHttpError(502, "gdrive_token_refresh_failed", "Google token response omitted access_token");
    }
    const expiresInSec = typeof data.expires_in === "number" && Number.isFinite(data.expires_in) && data.expires_in > 0
      ? data.expires_in
      : 3600;
    if (cacheEpoch === expectedEpoch) {
      cachedAccessToken = {
        token: accessToken,
        expiresAtMs: now().getTime() + expiresInSec * 1000,
      };
    }
    return accessToken;
  }

  async function getAccessToken(): Promise<string> {
    const currentMs = now().getTime();
    if (cachedAccessToken && currentMs < cachedAccessToken.expiresAtMs - GDRIVE_TOKEN_REFRESH_LEAD_MS) {
      return cachedAccessToken.token;
    }
    if (!refreshInFlight) {
      const startEpoch = cacheEpoch;
      const promise = refreshAccessToken(startEpoch).finally(() => {
        if (refreshInFlight === promise) {
          refreshInFlight = null;
        }
      });
      refreshInFlight = promise;
    }
    return refreshInFlight;
  }

  async function fetchDriveJson(pathWithQuery: string, accessToken: string, maxBytes = 256 * 1024): Promise<Record<string, unknown>> {
    const res = await pinnedFetch(
      `${pinnedApiOrigin}${pathWithQuery}`,
      pinnedApiOrigin,
      {
        method: "GET",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          Accept: "application/json",
        },
      },
      GDRIVE_HTTP_TIMEOUT_MS,
    );
    if (res.status === 401) {
      clearAccessTokenCache();
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (res.status === 404) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveHttpError(404, "file_not_found", "Google Drive file or folder not found");
    }
    if (!res.ok) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveHttpError(502, "gdrive_api_error", `Google Drive API returned HTTP ${res.status}`);
    }
    const raw = await readBoundedBytes(res, maxBytes);
    try {
      return JSON.parse(raw.toString("utf8")) as Record<string, unknown>;
    } catch {
      throw new GdriveHttpError(502, "gdrive_api_error", "Google Drive API returned invalid JSON");
    }
  }

  async function fetchFileMeta(fileId: string, accessToken: string): Promise<DriveFileMeta> {
    const fields = encodeURIComponent("id,name,mimeType,size,modifiedTime,webViewLink,parents,trashed");
    const raw = await fetchDriveJson(`/drive/v3/files/${encodeURIComponent(fileId)}?fields=${fields}`, accessToken, 64 * 1024);
    const meta = normalizeDriveFileMeta(raw);
    if (!meta) throw new GdriveHttpError(502, "gdrive_api_error", "Invalid Drive file metadata");
    return meta;
  }

  async function fetchParentInfo(
    folderId: string,
    accessToken: string,
  ): Promise<{ id: string; parents: string[]; trashed: boolean } | null> {
    try {
      const raw = await fetchDriveJson(
        `/drive/v3/files/${encodeURIComponent(folderId)}?fields=${encodeURIComponent("id,parents,trashed")}`,
        accessToken,
        32 * 1024,
      );
      const id = typeof raw.id === "string" ? raw.id : "";
      if (!id) return null;
      const parents = Array.isArray(raw.parents)
        ? raw.parents.filter((p): p is string => typeof p === "string")
        : [];
      return { id, parents, trashed: raw.trashed === true };
    } catch (error) {
      if (error instanceof GdriveHttpError && error.status === 404) return null;
      throw error;
    }
  }

  /**
   * Server-side folder allowlist verification. Walks `parents` upward with
   * cycle detection, bounded depth, bounded API lookups, and trashed checks
   * (including on directly matched allowed folders).
   */
  async function isFileInAllowedFolders(
    accessToken: string,
    file: { id: string; parents: string[]; trashed?: boolean },
    allowedFolderIds: string[],
    memo?: Map<string, boolean>,
  ): Promise<boolean> {
    const allowedSet = new Set(allowedFolderIds);
    if (allowedSet.size === 0 || file.trashed) return false;

    const isAllowedFolderActive = async (folderId: string): Promise<boolean> => {
      if (memo?.has(folderId)) return memo.get(folderId) === true;
      const info = await fetchParentInfo(folderId, accessToken);
      const active = Boolean(info && !info.trashed);
      memo?.set(folderId, active);
      return active;
    };

    if (allowedSet.has(file.id)) {
      return await isAllowedFolderActive(file.id);
    }

    const visited = new Set<string>([file.id]);
    const queue: Array<{ id: string; depth: number }> = [];
    for (const p of file.parents) {
      if (allowedSet.has(p)) {
        if (await isAllowedFolderActive(p)) return true;
        continue;
      }
      if (memo?.get(p) === true) return true;
      if (memo?.get(p) === false) continue;
      if (validateDriveId(p) && !visited.has(p)) {
        visited.add(p);
        queue.push({ id: p, depth: 1 });
      }
    }

    let lookups = 0;
    while (queue.length > 0 && lookups < GDRIVE_MAX_ANCESTOR_LOOKUPS) {
      const current = queue.shift()!;
      if (current.depth > GDRIVE_MAX_ANCESTOR_DEPTH) continue;
      if (memo?.has(current.id)) {
        if (memo.get(current.id) === true) return true;
        continue;
      }
      lookups += 1;
      const info = await fetchParentInfo(current.id, accessToken);
      if (!info || info.trashed) {
        memo?.set(current.id, false);
        continue;
      }
      for (const p of info.parents) {
        if (allowedSet.has(p)) {
          if (await isAllowedFolderActive(p)) {
            memo?.set(current.id, true);
            return true;
          }
          continue;
        }
        if (memo?.get(p) === true) {
          memo?.set(current.id, true);
          return true;
        }
      }
      if (current.depth < GDRIVE_MAX_ANCESTOR_DEPTH) {
        for (const p of info.parents) {
          if (validateDriveId(p) && !visited.has(p)) {
            visited.add(p);
            queue.push({ id: p, depth: current.depth + 1 });
          }
        }
      }
    }
    return false;
  }

  const relay = createGdriveRelayModule({
    db,
    hubId,
    env,
    pinnedApiOrigin,
    nowIso,
    getConnection,
    getAccessToken,
    clearAccessTokenCache,
    pinnedFetch,
    assertPinnedUrl,
    readBoundedBytes,
    fetchDriveJson,
    validateDriveId,
    escapeDriveQueryLiteral,
    httpTimeoutMs: GDRIVE_HTTP_TIMEOUT_MS,
  });

  function statusPayload(): Record<string, unknown> {
    const creds = getOAuthCredentials();
    const vaultState = vault.isKeyReady();
    const conn = getConnection();
    const scopeMode = conn ? normalizeScopeMode(conn.scope_mode) : "unset";
    const allowedFolderIds = conn ? parseFolderIdList(conn.allowed_folder_ids_json) : [];
    const relayEnabled = isRelayScopeEnabled(conn);
    return {
      ok: true,
      configured: creds !== null,
      vault_ready: vaultState.ready,
      ...(vaultState.error ? { vault_error: vaultState.error } : {}),
      connected: conn !== null,
      email: conn?.connected_email ?? null,
      scope: conn?.scope ?? "",
      scope_mode: scopeMode,
      allowed_folder_ids: allowedFolderIds,
      relay_enabled: relayEnabled,
      relay_folder_id: relayEnabled ? (conn?.relay_folder_id ?? null) : null,
      relay_folder_name: relayEnabled ? (conn?.relay_folder_name ?? null) : null,
      relay_max_bytes: relay.maxBytes,
      connected_at: conn?.connected_at ?? null,
      updated_at: conn?.updated_at ?? null,
      oauth_testing_mode_warning: GDRIVE_OAUTH_TESTING_WARNING,
    };
  }

  function purgeExpiredStates(): void {
    db.run("DELETE FROM gdrive_oauth_states WHERE hub_id = ? AND (expires_at <= ? OR used_at IS NOT NULL)", [
      hubId,
      nowIso(),
    ]);
  }

  // --- Handlers --------------------------------------------------------------

  async function handleOAuthStart(req: Request, url: URL): Promise<Response> {
    const creds = getOAuthCredentials();
    if (!creds) {
      return jsonNoStore({ error: "gdrive_not_configured", message: "Google Drive OAuth env vars are not set" }, 503);
    }
    try {
      vault.resolveMasterKey();
    } catch (error) {
      if (error instanceof VaultHttpError) {
        return jsonNoStore({ error: error.code, message: error.message }, error.status);
      }
      return jsonNoStore({ error: "vault_unconfigured", message: "Vault is not ready" }, 503);
    }

    let enableRelay = false;
    let rawBodyText = "";
    try {
      const bodyBuf = await readBoundedBytes(new Response(req.body, { headers: req.headers }), 4 * 1024);
      rawBodyText = bodyBuf.toString("utf8").trim();
    } catch (error) {
      if (error instanceof GdriveHttpError && error.status === 413) {
        return jsonNoStore({ error: "request_too_large", message: "Request body exceeds max allowed size (4096 bytes)" }, 413);
      }
      throw error;
    }
    if (rawBodyText) {
      let parsed: unknown;
      try {
        parsed = JSON.parse(rawBodyText);
      } catch {
        return jsonNoStore({ error: "invalid_request", message: "Invalid JSON body" }, 400);
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        return jsonNoStore({ error: "invalid_request", message: "Expected a JSON object" }, 400);
      }
      const bodyObj = parsed as Record<string, unknown>;
      if (bodyObj.enable_relay !== undefined) {
        if (typeof bodyObj.enable_relay !== "boolean") {
          return jsonNoStore({ error: "invalid_request", message: "enable_relay must be a boolean" }, 400);
        }
        enableRelay = bodyObj.enable_relay;
      }
    }
    const requestedScope = enableRelay ? GDRIVE_SCOPE_WITH_RELAY : GDRIVE_SCOPE;

    purgeExpiredStates();
    const state = randomBytes(32).toString("base64url");
    const stateHash = sha256Hex(state);
    const codeVerifier = randomBytes(48).toString("base64url");
    const codeChallenge = sha256Base64Url(codeVerifier);
    const redirectUri = resolveRedirectUri(req, url);
    const createdAt = nowIso();
    const expiresAt = new Date(now().getTime() + GDRIVE_OAUTH_STATE_TTL_MS).toISOString();

    db.run(
      `INSERT INTO gdrive_oauth_states (state_hash, hub_id, code_verifier, redirect_uri, created_at, expires_at)
       VALUES (?, ?, ?, ?, ?, ?)`,
      [stateHash, hubId, codeVerifier, redirectUri, createdAt, expiresAt],
    );

    const authUrlObj = new URL(authEndpoint);
    authUrlObj.searchParams.set("client_id", creds.clientId);
    authUrlObj.searchParams.set("redirect_uri", redirectUri);
    authUrlObj.searchParams.set("response_type", "code");
    authUrlObj.searchParams.set("scope", requestedScope);
    authUrlObj.searchParams.set("access_type", "offline");
    authUrlObj.searchParams.set("prompt", "consent");
    authUrlObj.searchParams.set("state", state);
    authUrlObj.searchParams.set("code_challenge", codeChallenge);
    authUrlObj.searchParams.set("code_challenge_method", "S256");

    return jsonNoStore({
      ok: true,
      auth_url: authUrlObj.toString(),
      expires_in: Math.floor(GDRIVE_OAUTH_STATE_TTL_MS / 1000),
      redirect_uri: redirectUri,
      scope: requestedScope,
      relay_requested: enableRelay,
      oauth_testing_mode_warning: GDRIVE_OAUTH_TESTING_WARNING,
    });
  }

  function callbackResponse(req: Request, status: number, payload: Record<string, unknown>, title: string, message: string): Response {
    const accept = (req.headers.get("Accept") ?? "").toLowerCase();
    if (accept.includes("application/json") && !accept.includes("text/html")) {
      return jsonNoStore(payload, status);
    }
    const html = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escapeHtml(title)}</title><style>body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:480px;margin:64px auto;padding:0 24px;color:#111;line-height:1.5}h1{font-size:20px;margin-bottom:8px}p{font-size:14px;color:#444}</style></head><body><h1>${escapeHtml(title)}</h1><p>${escapeHtml(message)}</p></body></html>`;
    return htmlNoStore(html, status);
  }

  async function handleOAuthCallback(req: Request, url: URL): Promise<Response> {
    purgeExpiredStates();
    const state = url.searchParams.get("state") ?? "";
    if (!state) {
      return callbackResponse(req, 400, { error: "invalid_oauth_state" }, "Google Drive 연결 실패", "유효하지 않은 OAuth 요청입니다.");
    }
    const stateHash = sha256Hex(state);
    const ts = nowIso();
    // Atomic single-use consume: returns the row once and deletes it immediately.
    const consumed = db.query(
      `DELETE FROM gdrive_oauth_states
       WHERE state_hash = ? AND hub_id = ? AND used_at IS NULL AND expires_at > ?
       RETURNING code_verifier, redirect_uri`,
    ).get(stateHash, hubId, ts) as { code_verifier: string; redirect_uri: string } | null;

    if (!consumed || !consumed.code_verifier) {
      return callbackResponse(
        req,
        400,
        { error: "invalid_oauth_state", message: "OAuth state is invalid, expired, or already used" },
        "Google Drive 연결 실패",
        "인증 요청이 만료되었거나 이미 사용되었습니다. 다시 연결해 주세요.",
      );
    }

    const oauthError = url.searchParams.get("error");
    if (oauthError) {
      const safeErr = oauthError.replace(/[^A-Za-z0-9_.-]/g, "").slice(0, 64) || "access_denied";
      return callbackResponse(
        req,
        400,
        { error: "oauth_denied", detail: safeErr },
        "Google Drive 연결 취소",
        "Google 계정 인증이 취소되거나 거부되었습니다.",
      );
    }

    const code = url.searchParams.get("code") ?? "";
    if (!code) {
      return callbackResponse(req, 400, { error: "missing_oauth_code" }, "Google Drive 연결 실패", "인증 코드가 없습니다.");
    }

    const creds = getOAuthCredentials();
    if (!creds) {
      return callbackResponse(req, 503, { error: "gdrive_not_configured" }, "Google Drive 연결 실패", "서버에 Google Drive OAuth가 설정되어 있지 않습니다.");
    }

    try {
      vault.resolveMasterKey();
    } catch (error) {
      const errCode = error instanceof VaultHttpError ? error.code : "vault_unconfigured";
      return callbackResponse(req, 503, { error: errCode }, "Google Drive 연결 실패", "시크릿 볼트가 준비되지 않았습니다.");
    }

    const tokenBody = new URLSearchParams({
      client_id: creds.clientId,
      client_secret: creds.clientSecret,
      code,
      code_verifier: consumed.code_verifier,
      grant_type: "authorization_code",
      redirect_uri: consumed.redirect_uri,
    });

    let tokenRes: Response;
    try {
      tokenRes = await pinnedFetch(
        `${pinnedOauthOrigin}/token`,
        pinnedOauthOrigin,
        {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
          body: tokenBody.toString(),
        },
        GDRIVE_OAUTH_TIMEOUT_MS,
      );
    } catch (error) {
      const codeName = error instanceof GdriveHttpError ? error.code : "oauth_exchange_failed";
      return callbackResponse(req, 502, { error: codeName }, "Google Drive 연결 실패", "토큰 교환에 실패했습니다.");
    }

    let tokenData: Record<string, unknown> = {};
    try {
      const buf = await readBoundedBytes(tokenRes, 64 * 1024);
      tokenData = JSON.parse(buf.toString("utf8")) as Record<string, unknown>;
    } catch {
      return callbackResponse(req, 502, { error: "oauth_exchange_failed" }, "Google Drive 연결 실패", "토큰 응답을 읽을 수 없습니다.");
    }

    if (!tokenRes.ok) {
      return callbackResponse(req, 400, { error: "oauth_exchange_failed" }, "Google Drive 연결 실패", "Google 토큰 교환이 거부되었습니다.");
    }

    const accessToken = typeof tokenData.access_token === "string" ? tokenData.access_token : "";
    const refreshToken = typeof tokenData.refresh_token === "string" ? tokenData.refresh_token : "";
    const scope = typeof tokenData.scope === "string" && tokenData.scope.trim() ? tokenData.scope.trim() : GDRIVE_SCOPE;
    // Trust ONLY the actual granted scope string from Google (fails closed if omitted).
    const relayEnabled = hasGoogleOAuthScope(scope, GDRIVE_DRIVE_FILE_SCOPE) ? 1 : 0;
    const expiresInSec = typeof tokenData.expires_in === "number" && Number.isFinite(tokenData.expires_in) && tokenData.expires_in > 0
      ? tokenData.expires_in
      : 3600;

    if (!accessToken) {
      return callbackResponse(req, 502, { error: "oauth_exchange_failed" }, "Google Drive 연결 실패", "액세스 토큰이 응답에 없습니다.");
    }
    if (!refreshToken) {
      return callbackResponse(
        req,
        400,
        { error: "missing_refresh_token", message: "Google did not return a refresh_token" },
        "Google Drive 연결 실패",
        "refresh_token이 발급되지 않았습니다. 앱 권한을 해제한 뒤 다시 연결해 주세요.",
      );
    }

    let email = decodeJwtEmail(tokenData.id_token);
    if (!email) {
      try {
        const about = await fetchDriveJson("/drive/v3/about?fields=user(emailAddress)", accessToken, 32 * 1024);
        const user = about.user as Record<string, unknown> | undefined;
        if (user && typeof user.emailAddress === "string" && user.emailAddress.trim()) {
          email = user.emailAddress.trim();
        }
      } catch { /* email is optional metadata */ }
    }

    let vaultWrite: { entryName: string; created: boolean; previousValue: string | null };
    try {
      vaultWrite = upsertRefreshTokenInVault(refreshToken);
    } catch (error) {
      const codeName = error instanceof VaultHttpError ? error.code : "vault_write_failed";
      return callbackResponse(req, 503, { error: codeName }, "Google Drive 연결 실패", "토큰을 안전하게 저장하지 못했습니다.");
    }

    const tsDone = nowIso();
    // Always default to scope_mode = 'unset' after OAuth callback until user picks 'all' or 'folders'.
    // Clear relay_folder_id/name unless the same account reconnects with drive.file still granted.
    try {
      db.run(
        `INSERT INTO gdrive_connections (
           hub_id, connected_email, scope, scope_mode, allowed_folder_ids_json,
           relay_enabled, relay_folder_id, relay_folder_name,
           vault_entry_name, connected_at, updated_at
         ) VALUES (?, ?, ?, 'unset', '[]', ?, NULL, NULL, ?, ?, ?)
         ON CONFLICT(hub_id) DO UPDATE SET
           connected_email = excluded.connected_email,
           scope = excluded.scope,
           scope_mode = 'unset',
           allowed_folder_ids_json = '[]',
           relay_enabled = excluded.relay_enabled,
           relay_folder_id = CASE
             WHEN excluded.relay_enabled = 1
               AND gdrive_connections.connected_email IS NOT NULL
               AND gdrive_connections.connected_email = excluded.connected_email
             THEN gdrive_connections.relay_folder_id
             ELSE NULL
           END,
           relay_folder_name = CASE
             WHEN excluded.relay_enabled = 1
               AND gdrive_connections.connected_email IS NOT NULL
               AND gdrive_connections.connected_email = excluded.connected_email
             THEN gdrive_connections.relay_folder_name
             ELSE NULL
           END,
           vault_entry_name = excluded.vault_entry_name,
           connected_at = excluded.connected_at,
           updated_at = excluded.updated_at`,
        [hubId, email, scope, relayEnabled, vaultWrite.entryName, tsDone, tsDone],
      );
    } catch {
      // Roll back Vault mutation so we never orphan a newly written refresh_token.
      try {
        if (vaultWrite.created) {
          deleteRefreshTokenFromVault(vaultWrite.entryName);
        } else if (vaultWrite.previousValue !== null) {
          const existing = vault.getInternalEntryByName(vaultWrite.entryName);
          if (existing) {
            vault.patchEntry(
              existing.id,
              {
                value: vaultWrite.previousValue,
                service_hint: "oauth2.googleapis.com",
                allow_subdomains: false,
                allow_proxy: false,
                allow_lease: false,
                allowed_bots: [],
              },
              { internal: true },
            );
          }
        }
      } catch { /* best effort rollback */ }
      return callbackResponse(req, 500, { error: "gdrive_db_error" }, "Google Drive 연결 실패", "연결 정보를 저장하지 못했습니다.");
    }

    cacheEpoch += 1;
    refreshInFlight = null;
    cachedAccessToken = {
      token: accessToken,
      expiresAtMs: now().getTime() + expiresInSec * 1000,
    };

    return callbackResponse(
      req,
      200,
      {
        ok: true,
        connected: true,
        email,
        scope,
        scope_mode: "unset",
        allowed_folder_ids: [],
        relay_enabled: relayEnabled === 1,
        oauth_testing_mode_warning: GDRIVE_OAUTH_TESTING_WARNING,
      },
      "Google Drive 연결 완료",
      `${email ? `${email} 계정이 ` : ""}연결되었습니다. 앱으로 돌아가 접근 범위(전체 드라이브 또는 지정 폴더)를 선택해 주세요.`,
    );
  }

  async function handlePatchConfig(req: Request): Promise<Response> {
    const conn = getConnection();
    if (!conn) return jsonNoStore({ error: "gdrive_not_connected", message: "Google Drive is not connected" }, 409);

    let body: Record<string, unknown>;
    try {
      const parsed: unknown = await req.json();
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        return jsonNoStore({ error: "invalid_request", message: "Expected a JSON object" }, 400);
      }
      body = parsed as Record<string, unknown>;
    } catch {
      return jsonNoStore({ error: "invalid_request", message: "Invalid JSON body" }, 400);
    }

    const hasScopeMode = body.scope_mode !== undefined;
    const hasRelayFolder = body.relay_folder_id !== undefined;
    if (!hasScopeMode && !hasRelayFolder) {
      return jsonNoStore({ error: "invalid_scope_mode", message: "scope_mode must be 'all' or 'folders'" }, 400);
    }

    let nextScopeMode = normalizeScopeMode(conn.scope_mode);
    let nextAllowedIdsJson = conn.allowed_folder_ids_json;
    let nextRelayFolderId = conn.relay_folder_id;
    let nextRelayFolderName = conn.relay_folder_name;

    let accessToken: string | null = null;
    const ensureAccessToken = async (): Promise<string> => {
      if (!accessToken) accessToken = await getAccessToken();
      return accessToken;
    };

    if (hasScopeMode) {
      const mode = body.scope_mode;
      if (mode !== "all" && mode !== "folders") {
        return jsonNoStore({ error: "invalid_scope_mode", message: "scope_mode must be 'all' or 'folders'" }, 400);
      }

      let allowedIds: string[] = [];
      if (mode === "folders") {
        if (!Array.isArray(body.allowed_folder_ids) || body.allowed_folder_ids.length === 0) {
          return jsonNoStore({ error: "invalid_folder_ids", message: "allowed_folder_ids must contain at least 1 folder ID" }, 400);
        }
        const unique = new Set<string>();
        for (const item of body.allowed_folder_ids) {
          const valid = validateDriveId(item);
          if (!valid) {
            return jsonNoStore({ error: "invalid_folder_id", message: "Invalid Google Drive folder ID format" }, 400);
          }
          unique.add(valid);
        }
        if (unique.size > GDRIVE_MAX_ALLOWED_FOLDERS) {
          return jsonNoStore({ error: "too_many_folders", message: `Maximum ${GDRIVE_MAX_ALLOWED_FOLDERS} folders allowed` }, 400);
        }
        allowedIds = [...unique];

        // Validate each ID actually exists, is not trashed, and is a folder.
        const token = await ensureAccessToken();
        for (const folderId of allowedIds) {
          let meta: DriveFileMeta;
          try {
            meta = await fetchFileMeta(folderId, token);
          } catch (error) {
            if (error instanceof GdriveHttpError && error.status === 404) {
              return jsonNoStore({ error: "invalid_folder_id", folder_id: folderId, message: "Folder not found" }, 400);
            }
            throw error;
          }
          if (meta.trashed || meta.mimeType !== GDRIVE_FOLDER_MIME) {
            return jsonNoStore({ error: "invalid_folder_id", folder_id: folderId, message: "ID is not an active Drive folder" }, 400);
          }
        }
      }
      nextScopeMode = mode;
      nextAllowedIdsJson = JSON.stringify(allowedIds);
    }

    if (hasRelayFolder) {
      if (!isRelayScopeEnabled(conn)) {
        return jsonNoStore(
          { error: "relay_scope_not_enabled", message: "Google Drive relay scope (drive.file) is not enabled" },
          403,
        );
      }
      const relayFolderId = validateDriveId(body.relay_folder_id);
      if (!relayFolderId) {
        return jsonNoStore({ error: "invalid_folder_id", message: "Invalid Google Drive relay_folder_id format" }, 400);
      }
      const token = await ensureAccessToken();
      let rawMeta: Record<string, unknown>;
      try {
        rawMeta = await fetchDriveJson(
          `/drive/v3/files/${encodeURIComponent(relayFolderId)}?fields=${encodeURIComponent("id,name,mimeType,trashed,appProperties")}`,
          token,
          64 * 1024,
        );
      } catch (error) {
        if (error instanceof GdriveHttpError && error.status === 404) {
          return jsonNoStore({ error: "invalid_folder_id", folder_id: relayFolderId, message: "Folder not found" }, 400);
        }
        throw error;
      }
      const meta = normalizeDriveFileMeta(rawMeta);
      if (!meta || meta.trashed || meta.mimeType !== GDRIVE_FOLDER_MIME) {
        return jsonNoStore({ error: "invalid_folder_id", folder_id: relayFolderId, message: "ID is not an active Drive folder" }, 400);
      }
      const appProps = rawMeta.appProperties && typeof rawMeta.appProperties === "object" && !Array.isArray(rawMeta.appProperties)
        ? (rawMeta.appProperties as Record<string, unknown>)
        : {};
      if (appProps[GDRIVE_RELAY_APP_PROP_KEY] !== "1") {
        return jsonNoStore(
          {
            error: "relay_folder_not_tagged",
            folder_id: relayFolderId,
            message: "Relay folder must carry appProperties.openhubbot_relay='1'",
          },
          403,
        );
      }
      nextRelayFolderId = meta.id;
      nextRelayFolderName = meta.name || "openhubbot-relay";
    }

    db.run(
      `UPDATE gdrive_connections
       SET scope_mode = ?, allowed_folder_ids_json = ?, relay_folder_id = ?, relay_folder_name = ?, updated_at = ?
       WHERE hub_id = ?`,
      [nextScopeMode, nextAllowedIdsJson, nextRelayFolderId, nextRelayFolderName, nowIso(), hubId],
    );
    return jsonNoStore(statusPayload());
  }

  async function handleListFolders(url: URL): Promise<Response> {
    const conn = getConnection();
    if (!conn) return jsonNoStore({ error: "gdrive_not_connected", message: "Google Drive is not connected" }, 409);
    const accessToken = await getAccessToken();

    const q = (url.searchParams.get("q") ?? "").trim().slice(0, 200);
    const pageToken = (url.searchParams.get("page_token") ?? "").trim();
    const pageSizeRaw = Number.parseInt(url.searchParams.get("page_size") ?? "50", 10);
    const pageSize = Number.isInteger(pageSizeRaw) ? Math.max(1, Math.min(100, pageSizeRaw)) : 50;

    const clauses = [`mimeType = '${GDRIVE_FOLDER_MIME}'`, "trashed = false"];
    if (q) {
      clauses.push(`name contains '${escapeDriveQueryLiteral(q)}'`);
    }

    const params = new URLSearchParams({
      q: clauses.join(" and "),
      fields: "nextPageToken,files(id,name,parents,modifiedTime,webViewLink)",
      pageSize: String(pageSize),
      orderBy: "name",
    });
    if (pageToken) params.set("pageToken", pageToken);

    const data = await fetchDriveJson(`/drive/v3/files?${params.toString()}`, accessToken);
    const rawFiles = Array.isArray(data.files) ? data.files : [];
    const folders = rawFiles
      .map((item) => (item && typeof item === "object" ? normalizeDriveFileMeta(item as Record<string, unknown>) : null))
      .filter((f): f is DriveFileMeta => f !== null)
      .map((f) => ({
        id: f.id,
        name: f.name,
        parents: f.parents,
        modified_time: f.modifiedTime,
        web_view_link: f.webViewLink,
      }));

    return jsonNoStore({
      ok: true,
      folders,
      next_page_token: typeof data.nextPageToken === "string" ? data.nextPageToken : null,
    });
  }

  async function handleListFiles(url: URL): Promise<Response> {
    const conn = getConnection();
    if (!conn) return jsonNoStore({ error: "gdrive_not_connected", message: "Google Drive is not connected" }, 409);
    const scopeMode = normalizeScopeMode(conn.scope_mode);
    if (scopeMode === "unset") {
      return jsonNoStore(
        { error: "scope_not_selected", message: "Choose Drive access scope ('all' or 'folders') before reading files" },
        409,
      );
    }

    const allowedFolderIds = parseFolderIdList(conn.allowed_folder_ids_json);
    if (scopeMode === "folders" && allowedFolderIds.length === 0) {
      return jsonNoStore({ error: "scope_not_selected", message: "No allowed folders configured" }, 409);
    }

    const q = (url.searchParams.get("q") ?? "").trim().slice(0, 200);
    const folderIdRaw = (url.searchParams.get("folder_id") ?? "").trim();
    const mimeFilterRaw = (url.searchParams.get("mime_type") ?? "").trim().slice(0, 128);
    const pageToken = (url.searchParams.get("page_token") ?? "").trim();
    const pageSizeRaw = Number.parseInt(url.searchParams.get("page_size") ?? "25", 10);
    const pageSize = Number.isInteger(pageSizeRaw) ? Math.max(1, Math.min(100, pageSizeRaw)) : 25;

    const accessToken = await getAccessToken();
    const clauses: string[] = ["trashed = false"];

    if (folderIdRaw) {
      const folderId = validateDriveId(folderIdRaw);
      if (!folderId) return jsonNoStore({ error: "invalid_folder_id", message: "Invalid folder_id format" }, 400);
      if (scopeMode === "folders") {
        let folderMeta: DriveFileMeta;
        try {
          folderMeta = await fetchFileMeta(folderId, accessToken);
        } catch (error) {
          if (error instanceof GdriveHttpError && error.status === 404) {
            return jsonNoStore({ error: "folder_forbidden", message: "Requested folder is outside allowed Drive scope" }, 403);
          }
          throw error;
        }
        if (folderMeta.trashed) {
          return jsonNoStore({ error: "folder_forbidden", message: "Requested folder is outside allowed Drive scope" }, 403);
        }
        const allowed = await isFileInAllowedFolders(accessToken, folderMeta, allowedFolderIds);
        if (!allowed) {
          return jsonNoStore({ error: "folder_forbidden", message: "Requested folder is outside allowed Drive scope" }, 403);
        }
      }
      clauses.push(`'${escapeDriveQueryLiteral(folderId)}' in parents`);
    } else if (scopeMode === "folders" && !q) {
      // Listing allowed root folders directly.
      const parentOr = allowedFolderIds.map((id) => `'${escapeDriveQueryLiteral(id)}' in parents`).join(" or ");
      clauses.push(`(${parentOr})`);
    }

    if (q) {
      const escaped = escapeDriveQueryLiteral(q);
      clauses.push(`(name contains '${escaped}' or fullText contains '${escaped}')`);
    }
    if (mimeFilterRaw) {
      clauses.push(`mimeType = '${escapeDriveQueryLiteral(mimeFilterRaw)}'`);
    }

    const fetchPageSize = scopeMode === "folders" && q && !folderIdRaw ? Math.min(100, pageSize * 3) : pageSize;
    const params = new URLSearchParams({
      q: clauses.join(" and "),
      fields: "nextPageToken,files(id,name,mimeType,size,modifiedTime,webViewLink,parents)",
      pageSize: String(fetchPageSize),
      orderBy: "modifiedTime desc",
    });
    if (pageToken) params.set("pageToken", pageToken);

    const data = await fetchDriveJson(`/drive/v3/files?${params.toString()}`, accessToken);
    const rawFiles = Array.isArray(data.files) ? data.files : [];
    const parsed = rawFiles
      .map((item) => (item && typeof item === "object" ? normalizeDriveFileMeta(item as Record<string, unknown>) : null))
      .filter((f): f is DriveFileMeta => f !== null);

    let filtered: DriveFileMeta[];
    if (scopeMode === "folders") {
      const memo = new Map<string, boolean>();
      filtered = [];
      for (const file of parsed) {
        if (await isFileInAllowedFolders(accessToken, file, allowedFolderIds, memo)) {
          filtered.push(file);
          if (filtered.length >= pageSize) break;
        }
      }
    } else {
      filtered = parsed.slice(0, pageSize);
    }

    return jsonNoStore({
      ok: true,
      scope_mode: scopeMode,
      files: filtered.map(publicDriveFile),
      next_page_token: typeof data.nextPageToken === "string" ? data.nextPageToken : null,
    });
  }

  async function handleReadFileContent(fileIdRaw: string): Promise<Response> {
    const fileId = validateDriveId(fileIdRaw);
    if (!fileId) {
      return jsonNoStore({ error: "invalid_file_id", message: "Invalid Google Drive file ID format" }, 400);
    }

    const conn = getConnection();
    if (!conn) return jsonNoStore({ error: "gdrive_not_connected", message: "Google Drive is not connected" }, 409);
    const scopeMode = normalizeScopeMode(conn.scope_mode);
    if (scopeMode === "unset") {
      return jsonNoStore(
        { error: "scope_not_selected", message: "Choose Drive access scope ('all' or 'folders') before reading files" },
        409,
      );
    }
    const allowedFolderIds = parseFolderIdList(conn.allowed_folder_ids_json);
    if (scopeMode === "folders" && allowedFolderIds.length === 0) {
      return jsonNoStore({ error: "scope_not_selected", message: "No allowed folders configured" }, 409);
    }

    const accessToken = await getAccessToken();
    const meta = await fetchFileMeta(fileId, accessToken);
    if (meta.trashed) {
      return jsonNoStore({ error: "file_not_found", message: "Google Drive file is in trash" }, 404);
    }

    if (scopeMode === "folders") {
      const allowed = await isFileInAllowedFolders(accessToken, meta, allowedFolderIds);
      if (!allowed) {
        return jsonNoStore({ error: "folder_forbidden", message: "File is outside allowed Drive folders" }, 403);
      }
    }

    const classification = classifyDriveFile(meta.mimeType, meta.name);
    if (classification.mode === "metadata_only") {
      return jsonNoStore({
        ok: true,
        ...publicDriveFile(meta),
        extractor: "metadata_only",
        untrusted_source: true,
        content_notice: GDRIVE_CONTENT_NOTICE,
        content: "",
        truncated: false,
      });
    }

    if (meta.size !== null && meta.size > classification.maxBytes) {
      return jsonNoStore(
        { error: "file_too_large", message: `File size (${meta.size}) exceeds max download limit (${classification.maxBytes})` },
        413,
      );
    }

    const downloadPath = classification.mode === "export"
      ? `/drive/v3/files/${encodeURIComponent(fileId)}/export?mimeType=${encodeURIComponent(classification.exportMime!)}`
      : `/drive/v3/files/${encodeURIComponent(fileId)}?alt=media`;

    const res = await pinnedFetch(
      `${pinnedApiOrigin}${downloadPath}`,
      pinnedApiOrigin,
      {
        method: "GET",
        headers: { Authorization: `Bearer ${accessToken}` },
      },
      GDRIVE_HTTP_TIMEOUT_MS,
    );
    if (res.status === 401) {
      clearAccessTokenCache();
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (!res.ok) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveHttpError(502, "gdrive_download_failed", `Google Drive download returned HTTP ${res.status}`);
    }

    const bytes = await readBoundedBytes(res, classification.maxBytes);
    let extracted;
    try {
      extracted = await extractDriveContent(classification, bytes, { commandExists: deps.commandExists });
    } catch (error) {
      if (error instanceof ZipGuardError) {
        return jsonNoStore({ error: error.code, message: error.message }, 422);
      }
      throw error;
    }

    return jsonNoStore({
      ok: true,
      ...publicDriveFile(meta),
      extractor: extracted.extractor,
      untrusted_source: true,
      content_notice: GDRIVE_CONTENT_NOTICE,
      content: extracted.content,
      truncated: extracted.truncated,
      ...(extracted.warning ? { warning: extracted.warning } : {}),
    });
  }

  async function handleDisconnect(): Promise<Response> {
    const conn = getConnection();
    const entryName = conn?.vault_entry_name || GDRIVE_VAULT_ENTRY_NAME;
    let revoked = false;
    try {
      const refreshToken = readRefreshTokenFromVault(entryName);
      if (refreshToken) {
        try {
          const body = new URLSearchParams({ token: refreshToken });
          const res = await pinnedFetch(
            `${pinnedOauthOrigin}/revoke`,
            pinnedOauthOrigin,
            {
              method: "POST",
              headers: { "Content-Type": "application/x-www-form-urlencoded" },
              body: body.toString(),
            },
            GDRIVE_REVOKE_TIMEOUT_MS,
          );
          revoked = res.ok;
          try { await res.body?.cancel(); } catch { /* best effort */ }
        } catch {
          revoked = false;
        }
      }
      deleteRefreshTokenFromVault(entryName);
    } catch {
      // Best-effort cleanup even if Vault key is missing or entry already removed.
    }

    clearAccessTokenCache();
    db.run("DELETE FROM gdrive_connections WHERE hub_id = ?", [hubId]);
    db.run("DELETE FROM gdrive_oauth_states WHERE hub_id = ?", [hubId]);

    return jsonNoStore({
      ok: true,
      connected: false,
      revoked,
      scope_mode: "unset",
      allowed_folder_ids: [],
      relay_enabled: false,
      relay_folder_id: null,
      relay_folder_name: null,
    });
  }

  async function handleRoute(req: Request, url: URL, path: string, method: string): Promise<Response | null> {
    if (path !== "/api/integrations/gdrive" && !path.startsWith("/api/integrations/gdrive/")) {
      return null;
    }

    // Defense-in-depth: block all bot peer tokens explicitly (in addition to fail-closed peer_tokens.ts).
    if (deps.isBotPeerTokenCaller(req)) {
      return jsonNoStore(
        { error: "peer_token_forbidden", message: "Google Drive integration is restricted to human operators and internal HubBot" },
        403,
      );
    }

    try {
      if (method === "GET" && path === "/api/integrations/gdrive/oauth/callback") {
        return await handleOAuthCallback(req, url);
      }

      // All remaining routes require operator / hub-level authentication.
      if (!(await isOperatorAuthorized(req))) {
        return jsonNoStore({ error: "unauthorized", message: "Hub operator authentication required" }, 401);
      }

      if (method === "GET" && path === "/api/integrations/gdrive/status") {
        return jsonNoStore(statusPayload());
      }
      if (method === "POST" && path === "/api/integrations/gdrive/oauth/start") {
        return await handleOAuthStart(req, url);
      }
      if (method === "PATCH" && path === "/api/integrations/gdrive/config") {
        return await handlePatchConfig(req);
      }
      if (method === "DELETE" && path === "/api/integrations/gdrive") {
        return await handleDisconnect();
      }
      if (method === "GET" && path === "/api/integrations/gdrive/folders") {
        return await handleListFolders(url);
      }
      if (method === "GET" && path === "/api/integrations/gdrive/files") {
        return await handleListFiles(url);
      }
      const contentMatch = /^\/api\/integrations\/gdrive\/files\/([^/]+)\/content$/.exec(path);
      if (method === "GET" && contentMatch) {
        return await handleReadFileContent(contentMatch[1]!);
      }
      if (path.startsWith("/api/integrations/gdrive/relay/")) {
        const relayResp = await relay.handleRoute(req, url, path, method);
        if (relayResp) return relayResp;
      }

      return jsonNoStore({ error: "not_found", message: "Google Drive route not found" }, 404);
    } catch (error) {
      if (error instanceof GdriveHttpError) {
        return jsonNoStore({ error: error.code, message: error.message, ...(error.extra ?? {}) }, error.status);
      }
      if (error instanceof GdriveRelayHttpError) {
        return jsonNoStore({ error: error.code, message: error.message }, error.status);
      }
      if (error instanceof VaultHttpError) {
        return jsonNoStore({ error: error.code, message: error.message }, error.status);
      }
      return jsonNoStore({ error: "gdrive_error", message: "Internal Google Drive integration error" }, 500);
    }
  }

  return {
    hubId,
    ensureSchema: () => ensureGdriveSchema(db),
    handleRoute,
    handleOAuthCallback,
    clearAccessTokenCache,
    validateDriveId,
    escapeDriveQueryLiteral,
  };
}

export type GdriveModule = ReturnType<typeof createGdriveModule>;
