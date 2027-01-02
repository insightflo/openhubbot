/**
 * Broker Encrypted Secret Vault (Phase 2 Track 1, security-hardened).
 *
 * Self-contained subsystem: AES-256-GCM storage, per-bot keys, browser/human
 * session auth with per-source-IP rate limiting, one-time leases, and an
 * SSRF-hardened proxy-fetch that injects a secret only on an allow-listed
 * service_hint host. No dependency on broker.remote-hub.ts (same DI pattern as
 * broker/telephony.ts, broker/inspector.ts, broker/voice.ts).
 */

import type { Database } from "bun:sqlite";
import {
  createCipheriv,
  createDecipheriv,
  createHash,
  createHmac,
  randomBytes,
  scryptSync,
  timingSafeEqual,
} from "node:crypto";
import https from "node:https";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { RequestValidationError, resolvePublicHttpTarget } from "./link_preview";
import { createPinnedLookup } from "./web_fetch";

// --- Constants ---------------------------------------------------------------

export const VAULT_ADMIN_KEY_ENV = "CLAUDE_PEERS_VAULT_ADMIN_KEY";
export const VAULT_MASTER_KEY_ENV = "CLAUDE_PEERS_VAULT_MASTER_KEY";
export const VAULT_HUB_TOKEN_ENV = "CLAUDE_PEERS_HUB_TOKEN";
export const VAULT_KEY_FINGERPRINT_SETTING = "vault_master_key_fingerprint";
export const VAULT_KEY_FILE_NAME = ".vault.key";

export const VAULT_ENTRY_NAME_RE = /^[a-z0-9][a-z0-9._-]{1,63}$/;
export const VAULT_KINDS = ["api_key", "login", "token", "generic"] as const;
export type VaultKind = (typeof VAULT_KINDS)[number];
export const VAULT_KIND_SET = new Set<string>(VAULT_KINDS);

export const VAULT_MAX_VALUE_BYTES = 8192;
export const VAULT_PROXY_MIN_SECRET_CHARS = 16;
export const VAULT_PROXY_MAX_RESPONSE_BYTES = 1024 * 1024;
export const VAULT_PROXY_MAX_RETURN_CHARS = 256 * 1024;

/** `created_by` of an entry the hub itself works with. Nobody opens it to a bot. */
const OWN = "hub";
export const VAULT_ADMIN_KEY_MIN_LENGTH = 16;
export const VAULT_ADMIN_KEY_MAX_LENGTH = 512;
const VAULT_ADMIN_KEY_BODY_MAX_BYTES = 4096;
const VAULT_SCRYPT_ALGO = "scrypt";
const VAULT_SCRYPT_N = 16384;
const VAULT_SCRYPT_R = 8;
const VAULT_SCRYPT_P = 1;
const VAULT_SCRYPT_KEYLEN = 64;
const VAULT_SCRYPT_SALT_BYTES = 16;
const VAULT_SCRYPT_MAXMEM = 64 * 1024 * 1024;

const VAULT_SESSION_TTL_MS = 30 * 60_000;
const VAULT_RATE_LIMIT_WINDOW_MS = 5 * 60_000;
const VAULT_RATE_LIMIT_MAX_FAILURES = 5;
// Hard cap so spoofed headers / arbitrary source keys cannot grow memory.
const VAULT_RATE_LIMIT_MAX_BUCKETS = 4096;
const VAULT_RATE_LIMIT_PRUNE_THRESHOLD = 256;
const VAULT_TRUST_PROXY_ENV = "CLAUDE_PEERS_VAULT_TRUST_PROXY";
const VAULT_LOOPBACK_PEERS = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1", "::ffff:127.0.0.2", "localhost"]);

const VAULT_HINT_MASK = "••••••••";
export const VAULT_HINT_MASK_VALUE = VAULT_HINT_MASK;

export const VAULT_PUBLIC_SUFFIXES = [
  "co.kr",
  "or.kr",
  "go.kr",
  "com",
  "net",
  "org",
  "io",
  "github.io",
  "vercel.app",
  "pages.dev",
  "amazonaws.com",
  "workers.dev",
  "netlify.app",
  "herokuapp.com",
] as const;
// Shared hosting suffixes where a direct subdomain is attacker-controllable.
const VAULT_SHARED_HOSTING_SUFFIXES = [
  "github.io",
  "vercel.app",
  "pages.dev",
  "amazonaws.com",
  "workers.dev",
  "netlify.app",
  "herokuapp.com",
] as const;

export const VAULT_FORBIDDEN_HEADER_NAMES = new Set([
  "host",
  "content-length",
  "transfer-encoding",
  "connection",
  "keep-alive",
  "accept-encoding",
  "te",
  "trailer",
  "upgrade",
  "range",
  "if-range",
]);

const VAULT_ALLOWED_RESPONSE_HEADERS = new Set([
  "content-type",
  "x-request-id",
  "retry-after",
  "date",
  "cache-control",
]);

const VAULT_PROXY_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

// --- Errors ------------------------------------------------------------------

export class VaultHttpError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message = code) {
    super(message);
    this.name = "VaultHttpError";
    this.status = status;
    this.code = code;
  }
}

export function vaultHttpErrorResponse(error: VaultHttpError): Response {
  return Response.json({ error: error.code, message: error.message }, { status: error.status });
}

// --- Pure helpers ------------------------------------------------------------

export function scrubVaultEnv<T extends Record<string, string | undefined>>(baseEnv: T): T {
  const scrubbed: Record<string, string | undefined> = { ...baseEnv };
  delete scrubbed[VAULT_ADMIN_KEY_ENV];
  delete scrubbed[VAULT_MASTER_KEY_ENV];
  return scrubbed as T;
}

export function vaultSafeHint(value: string): string {
  if (typeof value !== "string" || value.length < 16) return VAULT_HINT_MASK;
  return `${VAULT_HINT_MASK}${value.slice(-4)}`;
}

/** Redact ONLY vault secrets whose raw length is >= 16 chars (raw + encodings). */
export function redactVaultText(text: string, secrets: string[]): string {
  if (typeof text !== "string" || !text || !Array.isArray(secrets) || secrets.length === 0) return text;
  const variants = new Set<string>();
  for (const secret of secrets) {
    if (typeof secret !== "string" || secret.length < 16) continue;
    variants.add(secret);
    variants.add(Buffer.from(secret, "utf8").toString("base64"));
    variants.add(Buffer.from(secret, "utf8").toString("base64url"));
    variants.add(encodeURIComponent(secret));
    const jsonEscaped = JSON.stringify(secret).slice(1, -1);
    if (jsonEscaped) variants.add(jsonEscaped);
  }
  if (!variants.size) return text;
  // Longest first so a composite variant never leaves a raw suffix behind.
  const ordered = [...variants].filter((v) => v.length > 0).sort((a, b) => b.length - a.length);
  let output = text;
  for (const variant of ordered) {
    if (!output.includes(variant)) continue;
    output = output.split(variant).join(VAULT_HINT_MASK);
  }
  return output;
}

function sha256Hex(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

function sha256Buffer(value: string): Buffer {
  return createHash("sha256").update(value, "utf8").digest();
}

function constantTimeEqualStrings(a: string, b: string): boolean {
  return timingSafeEqual(sha256Buffer(a), sha256Buffer(b));
}

export type VaultAdminKeySource = "env" | "db" | "none";
export type VaultMasterKeyState = "ready" | "missing" | "invalid" | "mismatch";

export interface VaultAdminKeyRow {
  hub_id: string;
  algo: string;
  salt_b64: string;
  hash_b64: string;
  params_json: string;
  updated_at: string;
  updated_by: string;
}

interface ScryptParams {
  N: number;
  r: number;
  p: number;
  keylen: number;
}

function parseScryptParams(raw: string): ScryptParams | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isPlainObject(parsed)) return null;
    const N = Number(parsed.N);
    const r = Number(parsed.r);
    const p = Number(parsed.p);
    const keylen = Number(parsed.keylen ?? VAULT_SCRYPT_KEYLEN);
    if (!Number.isInteger(N) || N !== VAULT_SCRYPT_N) return null;
    if (!Number.isInteger(r) || r !== VAULT_SCRYPT_R) return null;
    if (!Number.isInteger(p) || p !== VAULT_SCRYPT_P) return null;
    if (!Number.isInteger(keylen) || keylen !== VAULT_SCRYPT_KEYLEN) return null;
    return { N, r, p, keylen };
  } catch {
    return null;
  }
}

function isValidDbAdminKeyRow(row: VaultAdminKeyRow | null): row is VaultAdminKeyRow {
  if (!row || row.algo !== VAULT_SCRYPT_ALGO) return false;
  if (!parseScryptParams(row.params_json)) return false;
  try {
    const salt = Buffer.from(row.salt_b64 || "", "base64");
    const hash = Buffer.from(row.hash_b64 || "", "base64");
    return salt.length === VAULT_SCRYPT_SALT_BYTES && hash.length === VAULT_SCRYPT_KEYLEN;
  } catch {
    return false;
  }
}

function hashAdminKeyScrypt(raw: string): {
  algo: string;
  salt_b64: string;
  hash_b64: string;
  params_json: string;
} {
  const salt = randomBytes(VAULT_SCRYPT_SALT_BYTES);
  const derived = scryptSync(raw, salt, VAULT_SCRYPT_KEYLEN, {
    N: VAULT_SCRYPT_N,
    r: VAULT_SCRYPT_R,
    p: VAULT_SCRYPT_P,
    maxmem: VAULT_SCRYPT_MAXMEM,
  });
  return {
    algo: VAULT_SCRYPT_ALGO,
    salt_b64: salt.toString("base64"),
    hash_b64: derived.toString("base64"),
    params_json: JSON.stringify({
      N: VAULT_SCRYPT_N,
      r: VAULT_SCRYPT_R,
      p: VAULT_SCRYPT_P,
      keylen: VAULT_SCRYPT_KEYLEN,
    }),
  };
}

function verifyAdminKeyScrypt(raw: string, row: VaultAdminKeyRow): boolean {
  if (!raw || raw.length > VAULT_ADMIN_KEY_MAX_LENGTH) return false;
  if (!isValidDbAdminKeyRow(row)) return false;
  const params = parseScryptParams(row.params_json);
  if (!params) return false;
  try {
    const salt = Buffer.from(row.salt_b64, "base64");
    const expected = Buffer.from(row.hash_b64, "base64");
    const derived = scryptSync(raw, salt, params.keylen, {
      N: params.N,
      r: params.r,
      p: params.p,
      maxmem: VAULT_SCRYPT_MAXMEM,
    });
    if (derived.length !== expected.length) return false;
    return timingSafeEqual(derived, expected);
  } catch {
    return false;
  }
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function validateVaultEntryName(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const value = raw.trim();
  return VAULT_ENTRY_NAME_RE.test(value) ? value : null;
}

export function validateVaultServiceHint(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const value = raw.trim().toLowerCase();
  if (!value) return null;
  if (value.length > 253) return null;
  if (value.endsWith(".")) return null;
  // Reject single-label hostnames (no dot).
  if (!value.includes(".")) return null;
  // Valid FQDN hostname labels (no empty label, no leading/trailing hyphen).
  const labels = value.split(".");
  if (labels.length < 2) return null;
  for (const label of labels) {
    if (!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)) return null;
  }
  // An IP literal is not an FQDN. Reject IPv4-style all-numeric labels.
  if (labels.every((label) => /^[0-9]+$/.test(label))) return null;
  for (const suffix of VAULT_PUBLIC_SUFFIXES) {
    if (value === suffix) return null;
  }
  for (const suffix of VAULT_SHARED_HOSTING_SUFFIXES) {
    if (value.endsWith(`.${suffix}`)) return null;
  }
  return value;
}

export function validateVaultInjectHeader(raw: unknown): string | null {
  const value = raw === undefined || raw === null ? "Authorization" : typeof raw === "string" ? raw.trim() : null;
  if (!value) return null;
  if (!/^[A-Za-z0-9-]{1,80}$/.test(value)) return null;
  const lower = value.toLowerCase();
  if (VAULT_FORBIDDEN_HEADER_NAMES.has(lower)) return null;
  if (lower.startsWith("proxy-")) return null;
  return value;
}

export function validateVaultInjectPrefix(raw: unknown): string | null {
  const value = raw === undefined || raw === null ? "Bearer " : typeof raw === "string" ? raw : null;
  if (value === null) return null;
  if (value.length > 32) return null;
  if (/[\r\n]/.test(value)) return null;
  return value;
}

export function validateVaultUsername(raw: unknown): string | null | undefined {
  // `undefined` = invalid, `null` = clear.
  if (raw === undefined) return undefined;
  if (raw === null) return null;
  if (typeof raw !== "string") return undefined;
  if (raw.length > 200 || /[\r\n]/.test(raw)) return undefined;
  return raw;
}

export function validateVaultAllowedBots(raw: unknown): string[] | null {
  if (raw === undefined || raw === null) return [];
  if (!Array.isArray(raw)) return null;
  if (raw.length > 200) return null;
  const seen = new Set<string>();
  const list: string[] = [];
  for (const item of raw) {
    if (typeof item !== "string") return null;
    const trimmed = item.trim();
    if (!trimmed || trimmed.length > 200) return null;
    if (seen.has(trimmed)) continue;
    seen.add(trimmed);
    list.push(trimmed);
  }
  return list;
}

function parseMasterKey(raw: string): Buffer | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (/^[0-9a-fA-F]{64}$/.test(trimmed)) {
    const buffer = Buffer.from(trimmed, "hex");
    return buffer.length === 32 ? buffer : null;
  }
  if (/^[A-Za-z0-9+/]{43}=?$/.test(trimmed)) {
    try {
      const buffer = Buffer.from(trimmed, "base64");
      return buffer.length === 32 ? buffer : null;
    } catch {
      return null;
    }
  }
  return null;
}

function vaultAad(row: {
  hub_id: string;
  id: number;
  name: string;
  key_version: number;
  service_hint: string;
  allow_subdomains: number | boolean;
  inject_header: string;
  inject_prefix: string;
}): Buffer {
  const allow = typeof row.allow_subdomains === "boolean"
    ? (row.allow_subdomains ? 1 : 0)
    : Number(row.allow_subdomains || 0);
  return Buffer.from(
    `hub_vault:${row.hub_id}:${row.id}:${row.name}:${row.key_version}:${row.service_hint}:${allow}:${row.inject_header}:${row.inject_prefix}`,
    "utf8",
  );
}

function encryptVaultValue(key: Buffer, aad: Buffer, value: string): { ciphertext_b64: string; iv_b64: string; tag_b64: string } {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, iv, { authTagLength: 16 });
  cipher.setAAD(aad);
  const ciphertext = Buffer.concat([cipher.update(value, "utf8"), cipher.final()]);
  const tag = cipher.getAuthTag();
  if (tag.length !== 16) throw new VaultHttpError(500, "vault_encrypt_failed");
  return {
    ciphertext_b64: ciphertext.toString("base64"),
    iv_b64: iv.toString("base64"),
    tag_b64: tag.toString("base64"),
  };
}

function decryptVaultRow(key: Buffer, row: VaultEntryRow): string {
  try {
    const iv = Buffer.from(row.iv_b64 || "", "base64");
    const tag = Buffer.from(row.tag_b64 || "", "base64");
    const ciphertext = Buffer.from(row.ciphertext_b64 || "", "base64");
    if (iv.length !== 12 || tag.length !== 16) {
      throw new Error("invalid iv or auth tag length");
    }
    const decipher = createDecipheriv("aes-256-gcm", key, iv, { authTagLength: 16 });
    decipher.setAAD(vaultAad(row));
    decipher.setAuthTag(tag);
    const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
    return plaintext.toString("utf8");
  } catch {
    throw new VaultHttpError(500, "vault_decrypt_failed", "Vault entry could not be decrypted");
  }
}

// --- Row shapes --------------------------------------------------------------

export interface VaultEntryRow {
  id: number;
  hub_id: string;
  name: string;
  label: string;
  kind: string;
  service_hint: string;
  allow_subdomains: number;
  inject_header: string;
  inject_prefix: string;
  username: string | null;
  ciphertext_b64: string;
  iv_b64: string;
  tag_b64: string;
  key_version: number;
  hint: string;
  allowed_bots_json: string;
  allow_proxy: number;
  allow_lease: number;
  created_at: string;
  updated_at: string;
  created_by: string | null;
  source_approval_id: number | null;
}

export interface VaultBotKeyRow {
  id: number;
  hub_id: string;
  bot_id: string;
  label: string;
  key_prefix: string;
  key_hash: string;
  created_at: string;
  revoked_at: string | null;
}

export interface VaultLeaseRow {
  id: number;
  hub_id: string;
  entry_id: number;
  bot_id: string;
  approval_id: number | null;
  expires_at: string;
  redeemed_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface VaultBotAuth {
  bot_id: string;
  key_id: number;
}

export interface VaultLeaseMeta {
  entry_id: number;
  entry_name: string;
  bot_id: string;
  ttl_seconds: number;
  reason: string;
}

export interface VaultLeaseProjection {
  entry_name: string;
  bot_id: string;
  ttl_seconds: number;
  reason: string;
}

export interface VaultProxyTransportRequest {
  url: URL;
  target: { url: URL; address: string; family: 4 | 6 };
  method: string;
  headers: Record<string, string>;
  body?: string;
  timeoutMs: number;
}

export interface VaultProxyTransportResponse {
  status: number;
  headers: Record<string, string>;
  body: Buffer;
}

export type VaultProxyTransport = (
  request: VaultProxyTransportRequest,
) => Promise<VaultProxyTransportResponse>;

export interface VaultModuleDeps {
  db: Database;
  hubId?: string;
  env?: Record<string, string | undefined>;
  dbDir?: string;
  now?: () => Date;
  getRequestIp?: (req: Request) => string;
  resolveTargetFn?: (
    rawUrl: string,
    opts: { allowPrivate?: boolean; allowedPorts?: number[] },
  ) => Promise<{ url: URL; address: string; family: 4 | 6 }>;
  /** Injectable transport used for tests (never an env var). */
  transport?: VaultProxyTransport;
  /** Broker-provided callback that creates the lease approval card. */
  createLeaseApprovalCard?: (input: {
    botId: string;
    entryId: number;
    entryName: string;
    reason: string;
    ttlSeconds: number;
  }) => { approval: unknown };
}

export interface VaultInsertEntryInput {
  name: string;
  label: string;
  kind: string;
  service_hint?: string;
  allow_subdomains?: boolean | number;
  inject_header?: string;
  inject_prefix?: string;
  username?: string | null;
  value: string;
  allowed_bots?: string[];
  allow_proxy?: boolean | number;
  allow_lease?: boolean | number;
  created_by?: string | null;
  source_approval_id?: number | null;
}

// --- Schema ------------------------------------------------------------------

export function ensureVaultSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS secret_vault_entries (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      name TEXT NOT NULL,
      label TEXT NOT NULL,
      kind TEXT NOT NULL DEFAULT 'generic',
      service_hint TEXT NOT NULL DEFAULT '',
      allow_subdomains INTEGER NOT NULL DEFAULT 0,
      inject_header TEXT NOT NULL DEFAULT 'Authorization',
      inject_prefix TEXT NOT NULL DEFAULT 'Bearer ',
      username TEXT,
      ciphertext_b64 TEXT NOT NULL DEFAULT '',
      iv_b64 TEXT NOT NULL DEFAULT '',
      tag_b64 TEXT NOT NULL DEFAULT '',
      key_version INTEGER NOT NULL DEFAULT 1,
      hint TEXT NOT NULL DEFAULT '',
      allowed_bots_json TEXT NOT NULL DEFAULT '[]',
      allow_proxy INTEGER NOT NULL DEFAULT 1,
      allow_lease INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      created_by TEXT,
      source_approval_id INTEGER,
      UNIQUE(hub_id, name)
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_secret_vault_entries_hub ON secret_vault_entries(hub_id, id DESC)");
  db.run(`
    CREATE TABLE IF NOT EXISTS secret_vault_bot_keys (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      bot_id TEXT NOT NULL,
      label TEXT NOT NULL,
      key_prefix TEXT NOT NULL,
      key_hash TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL,
      revoked_at TEXT
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_secret_vault_bot_keys_bot ON secret_vault_bot_keys(hub_id, bot_id, id DESC)");
  db.run(`
    CREATE TABLE IF NOT EXISTS secret_vault_leases (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      entry_id INTEGER NOT NULL,
      bot_id TEXT NOT NULL,
      approval_id INTEGER,
      expires_at TEXT NOT NULL,
      redeemed_at TEXT,
      revoked_at TEXT,
      created_at TEXT NOT NULL
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_secret_vault_leases_bot ON secret_vault_leases(hub_id, bot_id, id DESC)");
  db.run("CREATE INDEX IF NOT EXISTS idx_secret_vault_leases_entry ON secret_vault_leases(hub_id, entry_id)");
  db.run(`
    CREATE TABLE IF NOT EXISTS secret_vault_audit (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      entry_id INTEGER,
      entry_name TEXT,
      action TEXT NOT NULL,
      actor TEXT,
      bot_id TEXT,
      detail TEXT,
      created_at TEXT NOT NULL
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_secret_vault_audit_hub ON secret_vault_audit(hub_id, id DESC)");
  db.run(`
    CREATE TABLE IF NOT EXISTS secret_vault_admin_keys (
      hub_id TEXT PRIMARY KEY,
      algo TEXT NOT NULL,
      salt_b64 TEXT NOT NULL,
      hash_b64 TEXT NOT NULL,
      params_json TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      updated_by TEXT NOT NULL
    )
  `);
}

// --- Default hardened transport (DNS-pinned, TLS 443 only) --------------------

function headerString(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value.join(", ");
  return value ?? "";
}

const defaultVaultProxyTransport: VaultProxyTransport = (input) => {
  return new Promise<VaultProxyTransportResponse>((resolve, reject) => {
    const hostname = input.target.url.hostname.replace(/^\[|\]$/g, "");
    let settled = false;
    const finish = (fn: () => void) => {
      if (settled) return;
      settled = true;
      fn();
    };
    const options: https.RequestOptions = {
      method: input.method,
      hostname,
      port: 443,
      path: input.target.url.pathname + input.target.url.search,
      headers: input.headers,
      agent: false,
      lookup: createPinnedLookup(input.target.address, input.target.family) as any,
      servername: hostname,
    };
    let req: ReturnType<typeof https.request>;
    const timer = setTimeout(() => {
      try { req?.destroy(); } catch { /* best effort */ }
      finish(() => reject(new VaultHttpError(504, "upstream_timeout", "Upstream request timed out")));
    }, Math.max(1, input.timeoutMs));
    try {
      req = https.request(options, (res) => {
        const status = res.statusCode ?? 0;
        if (status >= 300 && status < 400) {
          res.resume();
          clearTimeout(timer);
          finish(() => reject(new VaultHttpError(400, "redirect_blocked", "Redirects are not allowed")));
          return;
        }
        const encoding = headerString(res.headers["content-encoding"] as string | string[] | undefined).trim().toLowerCase();
        if (encoding && encoding !== "identity") {
          res.destroy();
          clearTimeout(timer);
          finish(() => reject(new VaultHttpError(400, "compressed_response_blocked", "Compressed responses are not allowed")));
          return;
        }
        const chunks: Buffer[] = [];
        let total = 0;
        let exceeded = false;
        res.on("data", (chunk: Buffer) => {
          if (exceeded) return;
          total += chunk.length;
          if (total > VAULT_PROXY_MAX_RESPONSE_BYTES) {
            exceeded = true;
            try { res.destroy(); } catch { /* best effort */ }
            clearTimeout(timer);
            finish(() => reject(new VaultHttpError(502, "response_too_large", "Upstream response is too large")));
            return;
          }
          chunks.push(chunk);
        });
        res.on("end", () => {
          if (exceeded) return;
          clearTimeout(timer);
          const headers: Record<string, string> = {};
          for (const [name, value] of Object.entries(res.headers)) {
            if (value === undefined) continue;
            headers[name.toLowerCase()] = headerString(value as string | string[]);
          }
          finish(() => resolve({ status, headers, body: Buffer.concat(chunks) }));
        });
        res.on("error", () => {
          if (exceeded) return;
          clearTimeout(timer);
          finish(() => reject(new VaultHttpError(502, "upstream_fetch_failed", "Upstream fetch failed")));
        });
      });
    } catch {
      clearTimeout(timer);
      finish(() => reject(new VaultHttpError(502, "upstream_fetch_failed", "Upstream fetch failed")));
      return;
    }
    req.on("error", () => {
      if (settled) return;
      clearTimeout(timer);
      finish(() => reject(new VaultHttpError(502, "upstream_fetch_failed", "Upstream fetch failed")));
    });
    req.setTimeout(Math.max(1, input.timeoutMs), () => {
      try { req.destroy(); } catch { /* best effort */ }
      clearTimeout(timer);
      finish(() => reject(new VaultHttpError(504, "upstream_timeout", "Upstream request timed out")));
    });
    if (typeof input.body === "string" && input.body.length) req.write(input.body);
    req.end();
  });
};

// --- Module ------------------------------------------------------------------

export function createVaultModule(deps: VaultModuleDeps) {
  const db = deps.db;
  const hubId = deps.hubId ?? "default";
  const env = deps.env ?? process.env;
  const nowFn = deps.now ?? (() => new Date());
  const resolveTargetFn = deps.resolveTargetFn ?? resolvePublicHttpTarget;
  const transportFn = deps.transport ?? defaultVaultProxyTransport;

  const activeSessions = new Map<string, number>(); // sha256(token) -> expiresAt ms
  const failedAttempts = new Map<string, number[]>(); // source ip -> failure timestamps

  ensureVaultSchema(db);

  const now = () => nowFn();
  const nowIso = () => nowFn().toISOString();

  function actualPeerIp(req: Request): string {
    if (deps.getRequestIp) {
      try {
        const value = (deps.getRequestIp(req) ?? "").trim();
        if (value) return value;
      } catch { /* fall through */ }
    }
    return "";
  }

  function rightmostForwardedIp(header: string): string {
    const parts = header.split(",").map((part) => part.trim()).filter(Boolean);
    return parts.length ? parts[parts.length - 1]! : "";
  }

  function sourceIp(req: Request): string {
    const peer = actualPeerIp(req);
    const trustProxy = (env[VAULT_TRUST_PROXY_ENV] ?? "") !== "0";
    // Never trust CF-Connecting-IP or X-Real-IP. Proxy headers are trusted
    // ONLY when the real TCP peer is loopback (local reverse proxy) and the
    // operator has not disabled proxy trust; then key solely on the rightmost
    // hop the proxy appended to X-Forwarded-For, falling back to the peer.
    // Non-loopback or unknown peers are keyed on their real socket address and
    // ignore every forwarded header so rotation cannot evade the limiter.
    if (peer && VAULT_LOOPBACK_PEERS.has(peer) && trustProxy) {
      const xff = rightmostForwardedIp(req.headers.get("x-forwarded-for") ?? "");
      if (xff) return xff;
    }
    return peer || "unknown";
  }

  function pruneExpiredFailures(currentMs: number): void {
    const cutoff = currentMs - VAULT_RATE_LIMIT_WINDOW_MS;
    for (const [ip, timestamps] of failedAttempts) {
      const kept = timestamps.filter((ts) => ts > cutoff);
      if (kept.length) failedAttempts.set(ip, kept);
      else failedAttempts.delete(ip);
    }
  }

  function enforceRateLimitCap(currentMs: number, protectIp?: string): void {
    if (failedAttempts.size <= VAULT_RATE_LIMIT_PRUNE_THRESHOLD) {
      if (failedAttempts.size > VAULT_RATE_LIMIT_MAX_BUCKETS) pruneExpiredFailures(currentMs);
    } else {
      pruneExpiredFailures(currentMs);
    }
    if (failedAttempts.size <= VAULT_RATE_LIMIT_MAX_BUCKETS) return;
    // Evict oldest buckets (by latest failure timestamp) until under the cap.
    const ranked = [...failedAttempts.entries()]
      .map(([ip, timestamps]) => ({ ip, latest: timestamps[timestamps.length - 1] ?? 0 }))
      .sort((a, b) => a.latest - b.latest);
    for (const entry of ranked) {
      if (failedAttempts.size <= VAULT_RATE_LIMIT_MAX_BUCKETS) break;
      if (protectIp && entry.ip === protectIp) continue;
      failedAttempts.delete(entry.ip);
    }
    if (failedAttempts.size > VAULT_RATE_LIMIT_MAX_BUCKETS && protectIp) {
      failedAttempts.delete(protectIp);
    }
  }

  function pruneRateLimit(ip: string, currentMs: number): number[] {
    const cutoff = currentMs - VAULT_RATE_LIMIT_WINDOW_MS;
    const list = (failedAttempts.get(ip) ?? []).filter((ts) => ts > cutoff);
    if (list.length) failedAttempts.set(ip, list);
    else failedAttempts.delete(ip);
    if (failedAttempts.size > VAULT_RATE_LIMIT_PRUNE_THRESHOLD) {
      enforceRateLimitCap(currentMs, ip);
    }
    return list;
  }

  function isRateLimited(ip: string): boolean {
    return pruneRateLimit(ip, now().getTime()).length >= VAULT_RATE_LIMIT_MAX_FAILURES;
  }

  function recordFailure(ip: string): void {
    const currentMs = now().getTime();
    const list = pruneRateLimit(ip, currentMs);
    list.push(currentMs);
    failedAttempts.set(ip, list);
    enforceRateLimitCap(currentMs, ip);
  }

  function clearFailures(ip: string): void {
    failedAttempts.delete(ip);
  }

  function pruneSessions(): void {
    const currentMs = now().getTime();
    for (const [hash, expiresAt] of activeSessions) {
      if (expiresAt <= currentMs) activeSessions.delete(hash);
    }
  }

  function hasActiveSession(): boolean {
    pruneSessions();
    return activeSessions.size > 0;
  }

  function verifySessionToken(token: string): boolean {
    if (!token) return false;
    pruneSessions();
    const hash = sha256Hex(token);
    const expiresAt = activeSessions.get(hash);
    if (!expiresAt) return false;
    if (expiresAt <= now().getTime()) {
      activeSessions.delete(hash);
      return false;
    }
    return true;
  }

  function issueSessionToken(): { token: string; expires_at: string } {
    const token = randomBytes(32).toString("hex");
    const expiresAtMs = now().getTime() + VAULT_SESSION_TTL_MS;
    activeSessions.set(sha256Hex(token), expiresAtMs);
    return { token, expires_at: new Date(expiresAtMs).toISOString() };
  }

  function hubToken(): string {
    return (env[VAULT_HUB_TOKEN_ENV] ?? "").trim();
  }

  function adminKey(): string {
    return (env[VAULT_ADMIN_KEY_ENV] ?? "").trim();
  }

  function masterRaw(): string {
    return (env[VAULT_MASTER_KEY_ENV] ?? "").trim();
  }

  function getDbDir(): string {
    return deps.dbDir ?? dirname(typeof (db as unknown as { filename?: string }).filename === "string"
      ? String((db as unknown as { filename?: string }).filename)
      : "peers.db");
  }

  function readMasterKeyFileRaw(): string | null {
    const keyPath = join(getDbDir(), VAULT_KEY_FILE_NAME);
    try {
      return readFileSync(keyPath, "utf8");
    } catch {
      return null;
    }
  }

  function getAdminKeyState(): {
    source: VaultAdminKeySource;
    updatedAt: string | null;
    dbRecord: VaultAdminKeyRow | null;
  } {
    const envAdmin = adminKey();
    if (envAdmin) {
      return { source: "env", updatedAt: null, dbRecord: null };
    }
    const row = db.query(
      "SELECT hub_id, algo, salt_b64, hash_b64, params_json, updated_at, updated_by FROM secret_vault_admin_keys WHERE hub_id = ?",
    ).get(hubId) as VaultAdminKeyRow | null;
    if (row) {
      return { source: "db", updatedAt: row.updated_at, dbRecord: row };
    }
    return { source: "none", updatedAt: null, dbRecord: null };
  }

  function verifyAdminKey(provided: string): boolean {
    if (typeof provided !== "string" || !provided) return false;
    const state = getAdminKeyState();
    if (state.source === "env") {
      return constantTimeEqualStrings(provided, adminKey());
    }
    if (state.source === "db" && state.dbRecord) {
      return verifyAdminKeyScrypt(provided.trim(), state.dbRecord);
    }
    return false;
  }

  function envAdminKeyValidationReason(): string | null {
    const token = hubToken();
    const admin = adminKey();
    if (!admin || admin.length < VAULT_ADMIN_KEY_MIN_LENGTH) {
      return "env_admin_key_too_short";
    }
    if (token && constantTimeEqualStrings(admin, token)) {
      return "env_admin_key_matches_hub_token";
    }
    const master = masterRaw();
    if (master && constantTimeEqualStrings(admin, master)) {
      return "env_admin_key_matches_master_key";
    }
    return null;
  }

  function inspectMasterKeyState(): VaultMasterKeyState {
    const master = masterRaw();
    const existingFingerprint = getSetting(VAULT_KEY_FINGERPRINT_SETTING);
    const entriesCount = countEntries();
    if (master) {
      const key = parseMasterKey(master);
      if (!key) return "invalid";
      const fp = fingerprintForKey(key);
      if (existingFingerprint && existingFingerprint !== fp) return "mismatch";
      if (!existingFingerprint && entriesCount > 0) return "mismatch";
      return "ready";
    }
    const fileContents = readMasterKeyFileRaw();
    if (fileContents !== null) {
      const key = parseMasterKey(fileContents);
      if (!key) return "invalid";
      const fp = fingerprintForKey(key);
      if (existingFingerprint && existingFingerprint !== fp) return "mismatch";
      if (!existingFingerprint && entriesCount > 0) return "mismatch";
      return "ready";
    }
    if (entriesCount > 0 || existingFingerprint) return "missing";
    return "ready";
  }

  function validateNewAdminKeyInput(body: Record<string, unknown>, opts: { requireConfirm?: boolean } = {}): string {
    const rawNew = body.new_admin_key;
    if (typeof rawNew !== "string") {
      throw new VaultHttpError(400, "invalid_admin_key", "new_admin_key is required");
    }
    const newKey = rawNew.trim();
    if (newKey.length < VAULT_ADMIN_KEY_MIN_LENGTH) {
      throw new VaultHttpError(400, "admin_key_too_short", `Admin key must be at least ${VAULT_ADMIN_KEY_MIN_LENGTH} characters`);
    }
    if (newKey.length > VAULT_ADMIN_KEY_MAX_LENGTH) {
      throw new VaultHttpError(400, "admin_key_too_long", `Admin key must be at most ${VAULT_ADMIN_KEY_MAX_LENGTH} characters`);
    }
    if (Object.hasOwn(body, "confirm_admin_key") || opts.requireConfirm) {
      const rawConfirm = body.confirm_admin_key;
      if (typeof rawConfirm !== "string") {
        throw new VaultHttpError(400, "admin_key_mismatch", "confirm_admin_key does not match new_admin_key");
      }
      const confirmKey = rawConfirm.trim();
      if (!constantTimeEqualStrings(newKey, confirmKey)) {
        throw new VaultHttpError(400, "admin_key_mismatch", "confirm_admin_key does not match new_admin_key");
      }
    }
    const token = hubToken();
    if (token && constantTimeEqualStrings(newKey, token)) {
      throw new VaultHttpError(400, "admin_key_matches_hub_token", "Admin key must differ from HUB_TOKEN");
    }
    const master = masterRaw();
    if (master && constantTimeEqualStrings(newKey, master)) {
      throw new VaultHttpError(400, "admin_key_matches_master_key", "Admin key must differ from master key");
    }
    const fileMaster = readMasterKeyFileRaw();
    if (fileMaster && fileMaster.trim() && constantTimeEqualStrings(newKey, fileMaster.trim())) {
      throw new VaultHttpError(400, "admin_key_matches_master_key", "Admin key must differ from master key");
    }
    return newKey;
  }

  function adminKeyStatusPayload(): Record<string, unknown> {
    const hubTokenReady = Boolean(hubToken());
    const masterKeyState = inspectMasterKeyState();
    const state = getAdminKeyState();
    let configured = false;
    let canSetup = false;
    let canChange = false;
    let reason: string | undefined;

    if (state.source === "env") {
      const envReason = envAdminKeyValidationReason();
      if (!hubTokenReady) {
        reason = "hub_token_missing";
      } else if (envReason) {
        reason = envReason;
      } else if (masterKeyState !== "ready") {
        reason = `master_key_${masterKeyState}`;
      } else {
        configured = true;
        reason = "env_locked";
      }
    } else if (state.source === "db") {
      const dbValid = isValidDbAdminKeyRow(state.dbRecord);
      if (!hubTokenReady) {
        reason = "hub_token_missing";
      } else if (!dbValid) {
        reason = "db_admin_key_invalid";
      } else if (masterKeyState !== "ready") {
        reason = `master_key_${masterKeyState}`;
      } else {
        configured = true;
        canChange = true;
      }
    } else {
      if (!hubTokenReady) {
        reason = "hub_token_missing";
      } else if (masterKeyState !== "ready") {
        reason = `master_key_${masterKeyState}`;
      } else {
        canSetup = true;
      }
    }

    const payload: Record<string, unknown> = {
      ok: true,
      configured,
      source: state.source,
      min_length: VAULT_ADMIN_KEY_MIN_LENGTH,
      max_length: VAULT_ADMIN_KEY_MAX_LENGTH,
      can_setup: canSetup,
      can_change: canChange,
      master_key_state: masterKeyState,
      hub_token_ready: hubTokenReady,
      updated_at: state.updatedAt,
    };
    if (reason) payload.reason = reason;
    return payload;
  }

  function checkPreconditions(): void {
    const token = hubToken();
    if (!token) throw new VaultHttpError(503, "vault_unconfigured", "Vault requires HUB_TOKEN");
    const state = getAdminKeyState();
    if (state.source === "none") {
      throw new VaultHttpError(503, "vault_unconfigured", "Vault admin key is missing or too short");
    }
    if (state.source === "env") {
      const admin = adminKey();
      if (!admin || admin.length < VAULT_ADMIN_KEY_MIN_LENGTH) {
        throw new VaultHttpError(503, "vault_unconfigured", "Vault admin key is missing or too short");
      }
      if (constantTimeEqualStrings(admin, token)) {
        throw new VaultHttpError(503, "vault_unconfigured", "Vault admin key must differ from HUB_TOKEN");
      }
      const master = masterRaw();
      if (master && constantTimeEqualStrings(admin, master)) {
        throw new VaultHttpError(503, "vault_unconfigured", "Vault admin key must differ from master key");
      }
    } else if (state.source === "db") {
      if (!isValidDbAdminKeyRow(state.dbRecord)) {
        throw new VaultHttpError(503, "vault_unconfigured", "Vault admin key record is invalid");
      }
    }
    const master = masterRaw();
    if (master && !parseMasterKey(master)) {
      throw new VaultHttpError(503, "vault_unconfigured", "Vault master key format is invalid");
    }
  }

  function getSetting(key: string): string | null {
    const row = db.query("SELECT value FROM hub_settings WHERE key = ?").get(key) as { value: string } | null;
    return row?.value ?? null;
  }

  function setSetting(key: string, value: string): void {
    db.run(
      "INSERT INTO hub_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
      [key, value],
    );
  }

  function countEntries(): number {
    const row = db.query("SELECT COUNT(*) AS n FROM secret_vault_entries").get() as { n: number } | null;
    return Number(row?.n ?? 0) || 0;
  }

  function fingerprintForKey(key: Buffer): string {
    return createHash("sha256").update(createHmac("sha256", key).update("peers-vault-key-check-v1").digest()).digest("hex");
  }

  function resolveMasterKey(): { key: Buffer; fingerprint: string } {
    checkPreconditions();
    const master = masterRaw();
    const existingFingerprint = getSetting(VAULT_KEY_FINGERPRINT_SETTING);
    const entriesCount = countEntries();
    let key: Buffer | null = null;

    if (master) {
      key = parseMasterKey(master);
      if (!key) throw new VaultHttpError(503, "vault_unconfigured", "Vault master key format is invalid");
    } else {
      const dbDir = getDbDir();
      const keyPath = join(dbDir, VAULT_KEY_FILE_NAME);
      let fileContents: string | null = null;
      try {
        fileContents = readFileSync(keyPath, "utf8");
      } catch {
        fileContents = null;
      }
      if (fileContents !== null) {
        key = parseMasterKey(fileContents);
        if (!key) throw new VaultHttpError(503, "vault_unconfigured", "Vault key file format is invalid");
      } else {
        // Fallback key file is ONLY allowed when there are no entries AND no
        // persisted fingerprint yet. Otherwise the missing key fails closed.
        if (entriesCount > 0 || existingFingerprint) {
          throw new VaultHttpError(503, "vault_key_mismatch", "Vault master key is missing");
        }
        try {
          mkdirSync(dbDir, { recursive: true });
        } catch { /* best effort */ }
        const generated = randomBytes(32);
        try {
          writeFileSync(keyPath, generated.toString("hex"), { mode: 0o600, flag: "wx" });
          key = generated;
        } catch (error) {
          const code = (error as { code?: string } | null)?.code;
          if (code !== "EEXIST") {
            throw new VaultHttpError(503, "vault_unconfigured", "Vault key file could not be created");
          }
          let raced: string | null = null;
          try { raced = readFileSync(keyPath, "utf8"); } catch { raced = null; }
          key = raced ? parseMasterKey(raced) : null;
          if (!key) throw new VaultHttpError(503, "vault_unconfigured", "Vault key file format is invalid");
        }
      }
    }

    const fingerprint = fingerprintForKey(key);
    if (existingFingerprint) {
      if (existingFingerprint !== fingerprint) {
        throw new VaultHttpError(503, "vault_key_mismatch", "Vault master key does not match stored fingerprint");
      }
    } else {
      if (entriesCount > 0) {
        throw new VaultHttpError(503, "vault_key_mismatch", "Vault master key fingerprint is missing for existing entries");
      }
      setSetting(VAULT_KEY_FINGERPRINT_SETTING, fingerprint);
    }
    return { key, fingerprint };
  }

  function audit(entry: {
    entry_id?: number | null;
    entry_name?: string | null;
    action: string;
    actor?: string | null;
    bot_id?: string | null;
    detail?: string | null;
  }): void {
    try {
      db.run(
        `INSERT INTO secret_vault_audit
         (hub_id, entry_id, entry_name, action, actor, bot_id, detail, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
        [
          hubId,
          entry.entry_id ?? null,
          entry.entry_name ?? null,
          entry.action,
          entry.actor ?? null,
          entry.bot_id ?? null,
          entry.detail ? redactVaultText(entry.detail, collectSecretsForRedaction()) : null,
          nowIso(),
        ],
      );
    } catch { /* audit must never break the request path */ }
  }

  function parseAllowedBots(row: VaultEntryRow): string[] {
    try {
      const parsed: unknown = JSON.parse(row.allowed_bots_json || "[]");
      if (!Array.isArray(parsed)) return [];
      return parsed.filter((v): v is string => typeof v === "string");
    } catch {
      return [];
    }
  }

  function publicEntry(row: VaultEntryRow): Record<string, unknown> {
    return {
      id: row.id,
      name: row.name,
      label: row.label,
      kind: row.kind,
      service_hint: row.service_hint,
      allow_subdomains: Number(row.allow_subdomains) === 1,
      inject_header: row.inject_header,
      inject_prefix: row.inject_prefix,
      username: row.username,
      hint: row.hint,
      allowed_bots: parseAllowedBots(row),
      allow_proxy: Number(row.allow_proxy) === 1,
      allow_lease: Number(row.allow_lease) === 1,
      key_version: Number(row.key_version) || 1,
      created_at: row.created_at,
      updated_at: row.updated_at,
      created_by: row.created_by,
      source_approval_id: row.source_approval_id,
    };
  }

  function publicBotKey(row: VaultBotKeyRow): Record<string, unknown> {
    return {
      id: row.id,
      bot_id: row.bot_id,
      label: row.label,
      key_prefix: row.key_prefix,
      created_at: row.created_at,
      revoked_at: row.revoked_at,
    };
  }

  function getEntryById(id: number): VaultEntryRow | null {
    return db.query("SELECT * FROM secret_vault_entries WHERE hub_id = ? AND id = ?").get(hubId, id) as VaultEntryRow | null;
  }

  function getEntryByName(name: string): VaultEntryRow | null {
    return db.query("SELECT * FROM secret_vault_entries WHERE hub_id = ? AND name = ?").get(hubId, name) as VaultEntryRow | null;
  }

  function normalizeNewEntryInput(input: VaultInsertEntryInput): {
    name: string;
    label: string;
    kind: string;
    service_hint: string;
    allow_subdomains: number;
    inject_header: string;
    inject_prefix: string;
    username: string | null;
    value: string;
    allowed_bots_json: string;
    allow_proxy: number;
    allow_lease: number;
  } {
    const name = validateVaultEntryName(input.name);
    if (!name) throw new VaultHttpError(400, "invalid_name", "Invalid vault entry name");
    if (typeof input.label !== "string") throw new VaultHttpError(400, "invalid_label", "Label must be a string");
    const label = input.label.trim();
    if (!label || label.length > 120) throw new VaultHttpError(400, "invalid_label", "Label must be 1..120 characters");
    if (typeof input.kind !== "string" || !VAULT_KIND_SET.has(input.kind)) {
      throw new VaultHttpError(400, "invalid_kind", "Invalid vault kind");
    }
    let serviceHint = "";
    if (input.service_hint !== undefined && input.service_hint !== null && input.service_hint !== "") {
      const validated = validateVaultServiceHint(input.service_hint);
      if (!validated) throw new VaultHttpError(400, "invalid_service_hint", "Invalid service_hint");
      serviceHint = validated;
    }
    const allowSubdomains = input.allow_subdomains === true || Number(input.allow_subdomains) === 1 ? 1 : 0;
    const injectHeader = validateVaultInjectHeader(input.inject_header);
    if (!injectHeader) throw new VaultHttpError(400, "invalid_inject_header", "Invalid inject_header");
    const injectPrefix = validateVaultInjectPrefix(input.inject_prefix);
    if (injectPrefix === null) throw new VaultHttpError(400, "invalid_inject_prefix", "Invalid inject_prefix");
    let username: string | null = null;
    if (input.username !== undefined) {
      const validatedUsername = validateVaultUsername(input.username);
      if (validatedUsername === undefined) throw new VaultHttpError(400, "invalid_username", "Invalid username");
      username = validatedUsername;
    }
    if (typeof input.value !== "string") throw new VaultHttpError(400, "invalid_value", "Secret value must be a string");
    const valueBytes = Buffer.byteLength(input.value, "utf8");
    if (valueBytes < 1 || valueBytes > VAULT_MAX_VALUE_BYTES) {
      throw new VaultHttpError(400, "invalid_value", "Secret value must be 1..8192 UTF-8 bytes");
    }
    const allowedBots = validateVaultAllowedBots(input.allowed_bots);
    if (allowedBots === null) throw new VaultHttpError(400, "invalid_allowed_bots", "Invalid allowed_bots");
    const allowProxy = input.allow_proxy === false || Number(input.allow_proxy) === 0 ? 0 : 1;
    const allowLease = input.allow_lease === true || Number(input.allow_lease) === 1 ? 1 : 0;
    return {
      name,
      label,
      kind: input.kind,
      service_hint: serviceHint,
      allow_subdomains: allowSubdomains,
      inject_header: injectHeader,
      inject_prefix: injectPrefix,
      username,
      value: input.value,
      allowed_bots_json: JSON.stringify(allowedBots),
      allow_proxy: allowProxy,
      allow_lease: allowLease,
    };
  }

  /**
   * Inserts a NEW encrypted vault entry inside the caller's transaction.
   * Duplicate name -> 409 vault_entry_exists (never overwrites). The ciphertext
   * is computed AFTER the row id is known (id is bound through AAD).
   */
  function insertEntry(input: VaultInsertEntryInput): { id: number; name: string; hint: string } {
    const normalized = normalizeNewEntryInput(input);
    const { key } = resolveMasterKey();
    const existing = getEntryByName(normalized.name);
    if (existing) throw new VaultHttpError(409, "vault_entry_exists", "Vault entry name already exists");
    const ts = nowIso();
    let id: number;
    try {
      const inserted = db.run(
        `INSERT INTO secret_vault_entries (
          hub_id, name, label, kind, service_hint, allow_subdomains, inject_header, inject_prefix,
          username, ciphertext_b64, iv_b64, tag_b64, key_version, hint, allowed_bots_json,
          allow_proxy, allow_lease, created_at, updated_at, created_by, source_approval_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '', 1, ?, ?, ?, ?, ?, ?, ?, ?)`,
        [
          hubId,
          normalized.name,
          normalized.label,
          normalized.kind,
          normalized.service_hint,
          normalized.allow_subdomains,
          normalized.inject_header,
          normalized.inject_prefix,
          normalized.username,
          VAULT_HINT_MASK,
          normalized.allowed_bots_json,
          normalized.allow_proxy,
          normalized.allow_lease,
          ts,
          ts,
          input.created_by ?? null,
          input.source_approval_id ?? null,
        ],
      );
      id = Number(inserted.lastInsertRowid);
    } catch (error) {
      const message = error instanceof Error ? error.message : "";
      if (/UNIQUE|constraint/i.test(message)) {
        throw new VaultHttpError(409, "vault_entry_exists", "Vault entry name already exists");
      }
      throw error;
    }
    const row = getEntryById(id);
    if (!row) throw new VaultHttpError(500, "vault_insert_failed", "Vault entry could not be read");
    const encrypted = encryptVaultValue(key, vaultAad(row), normalized.value);
    const hint = vaultSafeHint(normalized.value);
    db.run(
      "UPDATE secret_vault_entries SET ciphertext_b64 = ?, iv_b64 = ?, tag_b64 = ?, hint = ? WHERE id = ?",
      [encrypted.ciphertext_b64, encrypted.iv_b64, encrypted.tag_b64, hint, id],
    );
    audit({
      entry_id: id,
      entry_name: normalized.name,
      action: "create",
      actor: input.created_by ?? "human",
      detail: JSON.stringify({ kind: normalized.kind, service_hint: normalized.service_hint }),
    });
    return { id, name: normalized.name, hint };
  }

  function revokeLeasesForEntry(entryId: number, ts: string): number {
    const res = db.run(
      `UPDATE secret_vault_leases SET revoked_at = ?
       WHERE hub_id = ? AND entry_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL`,
      [ts, hubId, entryId],
    );
    return Number(res.changes) || 0;
  }

  function revokeLeasesForBot(botId: string, ts: string): number {
    const res = db.run(
      `UPDATE secret_vault_leases SET revoked_at = ?
       WHERE hub_id = ? AND bot_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL`,
      [ts, hubId, botId],
    );
    return Number(res.changes) || 0;
  }

  function patchEntry(id: number, body: Record<string, unknown>): VaultEntryRow {
    const row = getEntryById(id);
    if (!row) throw new VaultHttpError(404, "vault_entry_not_found", "Vault entry not found");
    if (row.created_by === OWN) throw new VaultHttpError(409, "hub_owned", "The hub itself works with this entry. Change it where you connected it.");
    const { key } = resolveMasterKey();
    const ts = nowIso();

    let label = row.label;
    if (Object.hasOwn(body, "label")) {
      if (typeof body.label !== "string") throw new VaultHttpError(400, "invalid_label", "Label must be a string");
      const trimmed = body.label.trim();
      if (!trimmed || trimmed.length > 120) throw new VaultHttpError(400, "invalid_label", "Label must be 1..120 characters");
      label = trimmed;
    }
    let kind = row.kind;
    if (Object.hasOwn(body, "kind")) {
      if (typeof body.kind !== "string" || !VAULT_KIND_SET.has(body.kind)) {
        throw new VaultHttpError(400, "invalid_kind", "Invalid vault kind");
      }
      kind = body.kind;
    }
    let serviceHint = row.service_hint;
    if (Object.hasOwn(body, "service_hint")) {
      if (body.service_hint === null || body.service_hint === "") {
        serviceHint = "";
      } else {
        const validated = validateVaultServiceHint(body.service_hint);
        if (!validated) throw new VaultHttpError(400, "invalid_service_hint", "Invalid service_hint");
        serviceHint = validated;
      }
    }
    let allowSubdomains = Number(row.allow_subdomains) === 1 ? 1 : 0;
    if (Object.hasOwn(body, "allow_subdomains")) {
      if (typeof body.allow_subdomains === "boolean") allowSubdomains = body.allow_subdomains ? 1 : 0;
      else if (typeof body.allow_subdomains === "number" && (body.allow_subdomains === 0 || body.allow_subdomains === 1)) {
        allowSubdomains = body.allow_subdomains;
      } else throw new VaultHttpError(400, "invalid_allow_subdomains", "allow_subdomains must be boolean");
    }
    let injectHeader = row.inject_header;
    if (Object.hasOwn(body, "inject_header")) {
      const validated = validateVaultInjectHeader(body.inject_header);
      if (!validated) throw new VaultHttpError(400, "invalid_inject_header", "Invalid inject_header");
      injectHeader = validated;
    }
    let injectPrefix = row.inject_prefix;
    if (Object.hasOwn(body, "inject_prefix")) {
      const validated = validateVaultInjectPrefix(body.inject_prefix);
      if (validated === null) throw new VaultHttpError(400, "invalid_inject_prefix", "Invalid inject_prefix");
      injectPrefix = validated;
    }
    let username = row.username;
    if (Object.hasOwn(body, "username")) {
      const validated = validateVaultUsername(body.username);
      if (validated === undefined) throw new VaultHttpError(400, "invalid_username", "Invalid username");
      username = validated;
    }
    let allowedBotsJson = row.allowed_bots_json;
    let aclChanged = false;
    if (Object.hasOwn(body, "allowed_bots")) {
      const validated = validateVaultAllowedBots(body.allowed_bots);
      if (validated === null) throw new VaultHttpError(400, "invalid_allowed_bots", "Invalid allowed_bots");
      allowedBotsJson = JSON.stringify(validated);
      aclChanged = allowedBotsJson !== row.allowed_bots_json;
    }
    let allowProxy = Number(row.allow_proxy) === 1 ? 1 : 0;
    if (Object.hasOwn(body, "allow_proxy")) {
      if (typeof body.allow_proxy !== "boolean" && body.allow_proxy !== 0 && body.allow_proxy !== 1) {
        throw new VaultHttpError(400, "invalid_allow_proxy", "allow_proxy must be boolean");
      }
      allowProxy = body.allow_proxy === true || Number(body.allow_proxy) === 1 ? 1 : 0;
    }
    let allowLease = Number(row.allow_lease) === 1 ? 1 : 0;
    const oldAllowLease = allowLease;
    if (Object.hasOwn(body, "allow_lease")) {
      if (typeof body.allow_lease !== "boolean" && body.allow_lease !== 0 && body.allow_lease !== 1) {
        throw new VaultHttpError(400, "invalid_allow_lease", "allow_lease must be boolean");
      }
      allowLease = body.allow_lease === true || Number(body.allow_lease) === 1 ? 1 : 0;
    }

    let newValue: string | null = null;
    let hint = row.hint;
    if (Object.hasOwn(body, "value")) {
      if (typeof body.value !== "string") throw new VaultHttpError(400, "invalid_value", "Secret value must be a string");
      const bytes = Buffer.byteLength(body.value, "utf8");
      if (bytes < 1 || bytes > VAULT_MAX_VALUE_BYTES) {
        throw new VaultHttpError(400, "invalid_value", "Secret value must be 1..8192 UTF-8 bytes");
      }
      newValue = body.value;
      hint = vaultSafeHint(newValue);
    }

    const aadChanged = serviceHint !== row.service_hint
      || allowSubdomains !== (Number(row.allow_subdomains) === 1 ? 1 : 0)
      || injectHeader !== row.inject_header
      || injectPrefix !== row.inject_prefix;
    const needsReencrypt = newValue !== null || aadChanged;
    const aclLeaseChanged = aclChanged || allowLease !== oldAllowLease;

    db.transaction(() => {
      let ciphertext = row.ciphertext_b64;
      let iv = row.iv_b64;
      let tag = row.tag_b64;
      let keyVersion = Number(row.key_version) || 1;
      if (needsReencrypt) {
        let plaintext = newValue;
        if (plaintext === null) plaintext = decryptVaultRow(key, row);
        keyVersion += 1;
        const nextRow: VaultEntryRow = {
          ...row,
          label,
          kind,
          service_hint: serviceHint,
          allow_subdomains: allowSubdomains,
          inject_header: injectHeader,
          inject_prefix: injectPrefix,
          key_version: keyVersion,
        };
        const encrypted = encryptVaultValue(key, vaultAad(nextRow), plaintext);
        ciphertext = encrypted.ciphertext_b64;
        iv = encrypted.iv_b64;
        tag = encrypted.tag_b64;
      }
      db.run(
        `UPDATE secret_vault_entries
         SET label = ?, kind = ?, service_hint = ?, allow_subdomains = ?, inject_header = ?, inject_prefix = ?,
             username = ?, ciphertext_b64 = ?, iv_b64 = ?, tag_b64 = ?, key_version = ?, hint = ?,
             allowed_bots_json = ?, allow_proxy = ?, allow_lease = ?, updated_at = ?
         WHERE hub_id = ? AND id = ?`,
        [
          label,
          kind,
          serviceHint,
          allowSubdomains,
          injectHeader,
          injectPrefix,
          username,
          ciphertext,
          iv,
          tag,
          keyVersion,
          hint,
          allowedBotsJson,
          allowProxy,
          allowLease,
          ts,
          hubId,
          id,
        ],
      );
      if (needsReencrypt || aclLeaseChanged) {
        revokeLeasesForEntry(id, ts);
      }
    })();

    audit({
      entry_id: id,
      entry_name: row.name,
      action: "update",
      actor: "human",
      detail: JSON.stringify({
        reencrypted: needsReencrypt,
        acl_changed: aclChanged,
        allow_lease_changed: allowLease !== oldAllowLease,
      }),
    });
    return getEntryById(id)!;
  }

  function deleteEntry(id: number): void {
    const row = getEntryById(id);
    if (!row) throw new VaultHttpError(404, "vault_entry_not_found", "Vault entry not found");
    const ts = nowIso();
    db.transaction(() => {
      revokeLeasesForEntry(id, ts);
      db.run("DELETE FROM secret_vault_entries WHERE hub_id = ? AND id = ?", [hubId, id]);
    })();
    audit({ entry_id: id, entry_name: row.name, action: "delete", actor: "human" });
  }

  /** A secret the hub itself works with. No bot can use or lease it, and the owner sees it listed like any other. */
  const own = {
    /** Throws where the vault could not store anything. */
    ready(): void {
      checkPreconditions();
      resolveMasterKey();
    },
    store(name: string, label: string, value: string): void {
      db.transaction(() => {
        const old = getEntryByName(name);
        if (old) deleteEntry(old.id);
        insertEntry({ name, label, kind: "token", value, allow_proxy: false, allow_lease: false, created_by: OWN });
      })();
    },
    use(name: string, by: string): string {
      const row = getEntryByName(name);
      if (!row) throw new VaultHttpError(404, "vault_entry_not_found", "Vault entry not found");
      const value = decryptVaultRow(resolveMasterKey().key, row);
      audit({ entry_id: row.id, entry_name: row.name, action: "hub_use", actor: "hub", detail: by });
      return value;
    },
    remove(name: string): void {
      const row = getEntryByName(name);
      if (row) deleteEntry(row.id);
    },
    /** New whenever the admin key is, and tells nothing about it. Blank where the vault is not set up. */
    adminMark(): string {
      try {
        const { key } = resolveMasterKey();
        return createHmac("sha256", key).update(`peers-vault-admin-v1\n${adminKey() || getAdminKeyState().dbRecord?.hash_b64}`).digest("hex");
      } catch (error) {
        if (error instanceof VaultHttpError) return "";
        throw error;
      }
    },
  };

  // --- Auth ------------------------------------------------------------------

  function requireHumanAuth(req: Request): Response | null {
    try {
      checkPreconditions();
      resolveMasterKey();
    } catch (error) {
      if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
      throw error;
    }
    const ip = sourceIp(req);
    if (isRateLimited(ip)) {
      return Response.json({ error: "rate_limited", message: "Too many failed vault auth attempts" }, { status: 429 });
    }
    const token = (req.headers.get("X-Vault-Admin-Token") ?? "").trim();
    if (!token) {
      return Response.json({ error: "vault_human_auth_required", message: "Vault human authentication required" }, { status: 403 });
    }
    if (verifySessionToken(token) || verifyAdminKey(token)) {
      clearFailures(ip);
      return null;
    }
    recordFailure(ip);
    return Response.json({ error: "vault_human_auth_required", message: "Vault human authentication required" }, { status: 403 });
  }

  function authenticateBotKey(rawKey: string | null | undefined): VaultBotAuth {
    const key = (rawKey ?? "").trim();
    if (!key) throw new VaultHttpError(401, "vault_bot_auth_required", "Vault bot key required");
    try {
      checkPreconditions();
      resolveMasterKey();
    } catch (error) {
      if (error instanceof VaultHttpError) throw error;
      throw new VaultHttpError(503, "vault_unconfigured", "Vault is not configured");
    }
    const providedHash = sha256Buffer(key);
    const rows = db.query(
      "SELECT * FROM secret_vault_bot_keys WHERE hub_id = ? AND revoked_at IS NULL",
    ).all(hubId) as VaultBotKeyRow[];
    let matched: VaultBotKeyRow | null = null;
    for (const row of rows) {
      let rowHash: Buffer;
      try {
        rowHash = Buffer.from(row.key_hash, "hex");
      } catch {
        continue;
      }
      if (rowHash.length !== providedHash.length) continue;
      if (timingSafeEqual(rowHash, providedHash)) matched = row;
    }
    if (!matched) throw new VaultHttpError(401, "vault_bot_auth_required", "Vault bot key is invalid");
    return { bot_id: matched.bot_id, key_id: matched.id };
  }

  function requireBotAuth(req: Request): VaultBotAuth | Response {
    try {
      return authenticateBotKey(req.headers.get("X-Vault-Bot-Key"));
    } catch (error) {
      if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
      throw error;
    }
  }

  function isBotAuth(auth: VaultBotAuth | Response): auth is VaultBotAuth {
    return typeof auth === "object" && auth !== null && "bot_id" in auth && "key_id" in auth;
  }

  // --- Proxy fetch ------------------------------------------------------------

  async function proxyFetch(auth: VaultBotAuth, payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    const entryNameRaw = payload.vault_entry;
    const methodRaw = payload.method;
    const urlRaw = payload.url;
    const timeoutRaw = payload.timeout_ms;
    const headersRaw = payload.headers;
    const bodyRaw = payload.body;

    if (typeof entryNameRaw !== "string" || !entryNameRaw.trim()) {
      throw new VaultHttpError(400, "invalid_proxy_request", "vault_entry is required");
    }
    const entryName = entryNameRaw.trim();
    const method = typeof methodRaw === "string" ? methodRaw.toUpperCase() : "";
    if (!VAULT_PROXY_METHODS.has(method)) {
      throw new VaultHttpError(400, "invalid_proxy_request", "Unsupported HTTP method");
    }
    if (typeof urlRaw !== "string" || !urlRaw.trim()) {
      throw new VaultHttpError(400, "invalid_proxy_request", "url is required");
    }
    const rawUrl = urlRaw.trim();
    if (/vault:\/\//i.test(rawUrl)) {
      throw new VaultHttpError(400, "invalid_proxy_request", "vault:// URLs are not allowed");
    }
    let timeoutMs = 8000;
    if (timeoutRaw !== undefined && timeoutRaw !== null) {
      if (typeof timeoutRaw !== "number" || !Number.isInteger(timeoutRaw) || timeoutRaw < 1000 || timeoutRaw > 15000) {
        throw new VaultHttpError(400, "invalid_proxy_request", "timeout_ms must be 1000..15000");
      }
      timeoutMs = timeoutRaw;
    }
    const headers: Record<string, string> = {};
    if (headersRaw !== undefined && headersRaw !== null) {
      if (!isPlainObject(headersRaw)) throw new VaultHttpError(400, "invalid_proxy_request", "headers must be an object");
      for (const [name, value] of Object.entries(headersRaw)) {
        if (!name || /vault:\/\//i.test(name)) {
          throw new VaultHttpError(400, "invalid_proxy_request", "Invalid header name");
        }
        if (!/^[A-Za-z0-9-]{1,100}$/.test(name)) {
          throw new VaultHttpError(400, "invalid_proxy_request", "Invalid header name");
        }
        if (typeof value !== "string" || /[\r\n]/.test(value)) {
          throw new VaultHttpError(400, "invalid_proxy_request", "Invalid header value");
        }
        const lower = name.toLowerCase();
        if (VAULT_FORBIDDEN_HEADER_NAMES.has(lower) || lower.startsWith("proxy-")) {
          throw new VaultHttpError(400, "invalid_proxy_request", `Forbidden header: ${name}`);
        }
        headers[name] = value;
      }
    }
    let requestBody: string | undefined;
    if (bodyRaw !== undefined && bodyRaw !== null) {
      if (typeof bodyRaw !== "string") throw new VaultHttpError(400, "invalid_proxy_request", "body must be a string");
      requestBody = bodyRaw;
    }

    let parsedUrl: URL;
    try {
      parsedUrl = new URL(rawUrl);
    } catch {
      throw new VaultHttpError(400, "invalid_proxy_request", "Invalid URL");
    }
    if (parsedUrl.protocol !== "https:" || parsedUrl.username || parsedUrl.password) {
      throw new VaultHttpError(400, "invalid_proxy_request", "Only HTTPS URLs on port 443 are allowed");
    }
    if (parsedUrl.port && parsedUrl.port !== "443") {
      throw new VaultHttpError(400, "invalid_proxy_request", "Only HTTPS port 443 is allowed");
    }
    if (parsedUrl.port === "" && rawUrl.includes(":443")) {
      // explicit :443 normalizes to empty port — still allowed
    }
    const targetHost = parsedUrl.hostname.toLowerCase().replace(/\.+$/, "");
    if (!targetHost || targetHost === "localhost" || targetHost.endsWith(".localhost") || targetHost.endsWith(".local") || targetHost.endsWith(".internal")) {
      throw new VaultHttpError(400, "invalid_proxy_request", "Invalid target host");
    }

    const entry = getEntryByName(entryName);
    if (!entry) {
      audit({ entry_name: entryName, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "vault_entry_not_found" });
      throw new VaultHttpError(404, "vault_entry_not_found", "Vault entry not found");
    }
    if (Number(entry.allow_proxy) !== 1) {
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "allow_proxy_disabled" });
      throw new VaultHttpError(403, "vault_access_denied", "Proxy access is not allowed for this entry");
    }
    const allowedBots = parseAllowedBots(entry);
    if (!allowedBots.includes(auth.bot_id)) {
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "bot_not_allowed" });
      throw new VaultHttpError(403, "vault_access_denied", "Bot is not allowed to access this entry");
    }
    if (!entry.service_hint) {
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "service_hint_missing" });
      throw new VaultHttpError(403, "service_hint_mismatch", "Entry has no service_hint");
    }
    const exactMatch = targetHost === entry.service_hint;
    const subMatch = Number(entry.allow_subdomains) === 1 && targetHost.endsWith(`.${entry.service_hint}`);
    if (!exactMatch && !subMatch) {
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "service_hint_mismatch" });
      throw new VaultHttpError(403, "service_hint_mismatch", "Target host does not match service_hint");
    }
    const injectHeaderLower = entry.inject_header.toLowerCase();
    for (const name of Object.keys(headers)) {
      if (name.toLowerCase() === injectHeaderLower) {
        throw new VaultHttpError(400, "invalid_proxy_request", "inject_header must not be supplied by the bot");
      }
    }

    const { key } = resolveMasterKey();
    const secret = decryptVaultRow(key, entry);
    if (secret.length < VAULT_PROXY_MIN_SECRET_CHARS) {
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "secret_too_short_for_proxy" });
      throw new VaultHttpError(400, "secret_too_short_for_proxy", "Secret is too short to proxy safely");
    }

    let target: { url: URL; address: string; family: 4 | 6 };
    try {
      target = await resolveTargetFn(parsedUrl.toString(), { allowedPorts: [443] });
    } catch (error) {
      const message = error instanceof RequestValidationError || error instanceof Error ? error.message : "resolution failed";
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: `target_rejected:${redactVaultText(message, [secret])}` });
      throw new VaultHttpError(400, "invalid_proxy_request", "Target URL is not allowed");
    }

    // Build outbound headers: bot headers + injected secret + identity encoding.
    const outboundHeaders: Record<string, string> = {};
    for (const [name, value] of Object.entries(headers)) {
      const lower = name.toLowerCase();
      if (lower === injectHeaderLower || lower === "accept-encoding") continue;
      outboundHeaders[name] = value;
    }
    outboundHeaders[entry.inject_header] = `${entry.inject_prefix}${secret}`;
    outboundHeaders["Accept-Encoding"] = "identity";

    let response: VaultProxyTransportResponse;
    try {
      response = await transportFn({
        url: target.url,
        target,
        method,
        headers: outboundHeaders,
        body: requestBody,
        timeoutMs,
      });
    } catch (error) {
      if (error instanceof VaultHttpError) {
        if (error.code !== "redirect_blocked" && error.code !== "compressed_response_blocked" && error.code !== "response_too_large") {
          audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: error.code });
        }
        throw error;
      }
      audit({ entry_id: entry.id, entry_name: entry.name, action: "denied", actor: `bot:${auth.bot_id}`, bot_id: auth.bot_id, detail: "upstream_fetch_failed" });
      throw new VaultHttpError(502, "upstream_fetch_failed", "Upstream fetch failed");
    }

    if (response.status >= 300 && response.status < 400) {
      throw new VaultHttpError(400, "redirect_blocked", "Redirects are not allowed");
    }
    const respHeadersLower: Record<string, string> = {};
    for (const [name, value] of Object.entries(response.headers ?? {})) {
      respHeadersLower[name.toLowerCase()] = String(value ?? "");
    }
    const contentEncoding = (respHeadersLower["content-encoding"] ?? "").trim().toLowerCase();
    if (contentEncoding && contentEncoding !== "identity") {
      throw new VaultHttpError(400, "compressed_response_blocked", "Compressed responses are not allowed");
    }
    const responseBuffer = Buffer.isBuffer(response.body)
      ? response.body
      : Buffer.from(response.body ?? "");
    if (responseBuffer.length > VAULT_PROXY_MAX_RESPONSE_BYTES) {
      throw new VaultHttpError(502, "response_too_large", "Upstream response is too large");
    }

    const redactSecrets = [secret];
    const safeHeaders: Record<string, string> = {};
    for (const [name, value] of Object.entries(respHeadersLower)) {
      const allowed = VAULT_ALLOWED_RESPONSE_HEADERS.has(name)
        || name.startsWith("ratelimit-")
        || name.startsWith("x-ratelimit-");
      if (!allowed) continue;
      safeHeaders[name] = redactVaultText(value, redactSecrets);
    }
    let responseText = redactVaultText(responseBuffer.toString("utf8"), redactSecrets);
    let truncated = false;
    if (responseText.length > VAULT_PROXY_MAX_RETURN_CHARS) {
      responseText = responseText.slice(0, VAULT_PROXY_MAX_RETURN_CHARS);
      truncated = true;
    }
    audit({
      entry_id: entry.id,
      entry_name: entry.name,
      action: "proxy_call",
      actor: `bot:${auth.bot_id}`,
      bot_id: auth.bot_id,
      detail: JSON.stringify({ method, host: targetHost, status: response.status }),
    });
    return {
      ok: true,
      status: response.status,
      headers: safeHeaders,
      body: responseText,
      truncated,
    };
  }

  // --- Lease lifecycle --------------------------------------------------------

  function parseLeaseMeta(raw: unknown): VaultLeaseMeta | null {
    if (typeof raw !== "string" || !raw.trim()) return null;
    try {
      const parsed: unknown = JSON.parse(raw);
      if (!isPlainObject(parsed)) return null;
      const entryId = Number(parsed.entry_id);
      if (!Number.isInteger(entryId) || entryId <= 0) return null;
      const entryName = typeof parsed.entry_name === "string" ? parsed.entry_name.trim() : "";
      const botId = typeof parsed.bot_id === "string" ? parsed.bot_id.trim() : "";
      const ttlRaw = Number(parsed.ttl_seconds);
      const ttlSeconds = Number.isFinite(ttlRaw) ? Math.max(60, Math.min(300, Math.trunc(ttlRaw))) : 180;
      const reason = typeof parsed.reason === "string" ? parsed.reason.slice(0, 240) : "";
      if (!entryName || !botId) return null;
      return { entry_id: entryId, entry_name: entryName, bot_id: botId, ttl_seconds: ttlSeconds, reason };
    } catch {
      return null;
    }
  }

  function projectLeaseMeta(raw: unknown): VaultLeaseProjection | null {
    const meta = parseLeaseMeta(raw);
    if (!meta) return null;
    return {
      entry_name: meta.entry_name,
      bot_id: meta.bot_id,
      ttl_seconds: meta.ttl_seconds,
      reason: meta.reason,
    };
  }

  function requestLease(auth: VaultBotAuth, payload: Record<string, unknown>): { approval: unknown } {
    checkPreconditions();
    resolveMasterKey();
    const entryName = typeof payload.entry_name === "string" ? payload.entry_name.trim() : "";
    if (!validateVaultEntryName(entryName)) {
      throw new VaultHttpError(400, "invalid_lease_request", "entry_name is required");
    }
    const reasonRaw = payload.reason;
    if (typeof reasonRaw !== "string") throw new VaultHttpError(400, "invalid_lease_request", "reason is required");
    const reason = reasonRaw.trim();
    if (!reason || reason.length > 240) {
      throw new VaultHttpError(400, "invalid_lease_request", "reason must be 1..240 characters");
    }
    let ttlSeconds = 180;
    if (payload.ttl_seconds !== undefined && payload.ttl_seconds !== null) {
      if (typeof payload.ttl_seconds !== "number" || !Number.isInteger(payload.ttl_seconds)
        || payload.ttl_seconds < 60 || payload.ttl_seconds > 300) {
        throw new VaultHttpError(400, "invalid_lease_request", "ttl_seconds must be 60..300");
      }
      ttlSeconds = payload.ttl_seconds;
    }
    const entry = getEntryByName(entryName);
    if (!entry) throw new VaultHttpError(404, "vault_entry_not_found", "Vault entry not found");
    if (Number(entry.allow_lease) !== 1) {
      throw new VaultHttpError(403, "vault_access_denied", "Lease access is not allowed for this entry");
    }
    const allowedBots = parseAllowedBots(entry);
    if (!allowedBots.includes(auth.bot_id)) {
      throw new VaultHttpError(403, "vault_access_denied", "Bot is not allowed to lease this entry");
    }
    if (!deps.createLeaseApprovalCard) {
      throw new VaultHttpError(500, "lease_unavailable", "Lease approval card creation is unavailable");
    }
    const card = deps.createLeaseApprovalCard({
      botId: auth.bot_id,
      entryId: entry.id,
      entryName: entry.name,
      reason,
      ttlSeconds,
    });
    audit({
      entry_id: entry.id,
      entry_name: entry.name,
      action: "lease_request",
      actor: `bot:${auth.bot_id}`,
      bot_id: auth.bot_id,
      detail: JSON.stringify({ ttl_seconds: ttlSeconds }),
    });
    return { approval: card.approval };
  }

  /**
   * Inserts a lease for an approved lease card inside the caller's transaction.
   * Re-validates entry existence, allow_lease, and bot ACL.
   */
  function createLeaseForApproval(metaRaw: unknown, approvalId: number): { lease_id: number; expires_at: string; bot_id: string; entry_name: string } {
    const meta = parseLeaseMeta(metaRaw);
    if (!meta) throw new VaultHttpError(400, "invalid_lease_meta", "Invalid lease metadata");
    resolveMasterKey();
    const entry = getEntryById(meta.entry_id);
    if (!entry) throw new VaultHttpError(409, "vault_lease_invalid", "Vault entry no longer exists");
    if (Number(entry.allow_lease) !== 1) {
      throw new VaultHttpError(409, "vault_lease_invalid", "Lease access is no longer allowed");
    }
    if (!parseAllowedBots(entry).includes(meta.bot_id)) {
      throw new VaultHttpError(409, "vault_lease_invalid", "Bot is no longer allowed to lease this entry");
    }
    const ts = nowIso();
    const expiresAt = new Date(now().getTime() + meta.ttl_seconds * 1000).toISOString();
    const inserted = db.run(
      `INSERT INTO secret_vault_leases (hub_id, entry_id, bot_id, approval_id, expires_at, created_at)
       VALUES (?, ?, ?, ?, ?, ?)`,
      [hubId, entry.id, meta.bot_id, approvalId, expiresAt, ts],
    );
    const leaseId = Number(inserted.lastInsertRowid);
    audit({
      entry_id: entry.id,
      entry_name: entry.name,
      action: "lease_granted",
      actor: "human",
      bot_id: meta.bot_id,
      detail: JSON.stringify({ lease_id: leaseId, approval_id: approvalId }),
    });
    return { lease_id: leaseId, expires_at: expiresAt, bot_id: meta.bot_id, entry_name: entry.name };
  }

  function redeemLease(auth: VaultBotAuth, payload: Record<string, unknown>): Record<string, unknown> {
    checkPreconditions();
    const { key } = resolveMasterKey();
    const leaseIdRaw = payload.lease_id;
    if (typeof leaseIdRaw !== "number" || !Number.isInteger(leaseIdRaw) || leaseIdRaw <= 0) {
      throw new VaultHttpError(400, "invalid_lease_request", "lease_id is required");
    }
    const leaseId = leaseIdRaw;

    try {
      return db.transaction(() => {
        const ts = nowIso();
        const lease = db.query(
          "SELECT * FROM secret_vault_leases WHERE hub_id = ? AND id = ?",
        ).get(hubId, leaseId) as VaultLeaseRow | null;
        if (!lease || lease.bot_id !== auth.bot_id) {
          throw new VaultHttpError(404, "vault_lease_not_found", "Vault lease not found");
        }
        if (lease.redeemed_at || lease.revoked_at || lease.expires_at <= ts) {
          throw new VaultHttpError(410, "vault_lease_gone", "Vault lease is already used, revoked, or expired");
        }
        const keyRow = db.query(
          "SELECT id FROM secret_vault_bot_keys WHERE hub_id = ? AND id = ? AND bot_id = ? AND revoked_at IS NULL",
        ).get(hubId, auth.key_id, auth.bot_id) as { id: number } | null;
        if (!keyRow) {
          throw new VaultHttpError(410, "vault_lease_gone", "Vault bot key is no longer active");
        }
        const entry = getEntryById(lease.entry_id);
        if (!entry) throw new VaultHttpError(410, "vault_lease_gone", "Vault entry no longer exists");
        if (Number(entry.allow_lease) !== 1) throw new VaultHttpError(410, "vault_lease_gone", "Lease access is no longer allowed");
        if (!parseAllowedBots(entry).includes(auth.bot_id)) {
          throw new VaultHttpError(410, "vault_lease_gone", "Bot is no longer allowed to lease this entry");
        }
        const updated = db.run(
          `UPDATE secret_vault_leases SET redeemed_at = ?
           WHERE id = ? AND bot_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL AND expires_at > ?`,
          [ts, leaseId, auth.bot_id, ts],
        );
        if (Number(updated.changes) !== 1) {
          throw new VaultHttpError(410, "vault_lease_gone", "Vault lease is already used, revoked, or expired");
        }
        const value = decryptVaultRow(key, entry);
        audit({
          entry_id: entry.id,
          entry_name: entry.name,
          action: "lease_redeem",
          actor: `bot:${auth.bot_id}`,
          bot_id: auth.bot_id,
          detail: JSON.stringify({ lease_id: leaseId }),
        });
        return {
          ok: true,
          entry_name: entry.name,
          kind: entry.kind,
          username: entry.username,
          value,
          expires_at: lease.expires_at,
        };
      })();
    } catch (error) {
      if (error instanceof VaultHttpError) throw error;
      throw new VaultHttpError(500, "vault_lease_failed", "Vault lease redemption failed");
    }
  }

  // --- Redaction helpers ------------------------------------------------------

  function collectSecretsForRedaction(): string[] {
    if (countEntries() === 0) return [];
    try {
      const { key } = resolveMasterKey();
      const rows = db.query("SELECT * FROM secret_vault_entries WHERE hub_id = ?").all(hubId) as VaultEntryRow[];
      const secrets: string[] = [];
      for (const row of rows) {
        try {
          secrets.push(decryptVaultRow(key, row));
        } catch { /* skip unreadable rows */ }
      }
      return secrets;
    } catch {
      return [];
    }
  }

  function redactKnownSecrets(text: string): string {
    const secrets = collectSecretsForRedaction();
    return secrets.length ? redactVaultText(text, secrets) : text;
  }

  // --- HTTP route handling ----------------------------------------------------

  async function readJsonBody(req: Request, maxBytes?: number): Promise<Record<string, unknown>> {
    let parsed: unknown;
    try {
      if (maxBytes && maxBytes > 0) {
        const lenHeader = req.headers.get("content-length");
        if (lenHeader) {
          const declared = Number(lenHeader);
          if (Number.isFinite(declared) && declared > maxBytes) {
            throw new VaultHttpError(413, "payload_too_large", "Request body is too large");
          }
        }
        const raw = await req.text();
        if (Buffer.byteLength(raw, "utf8") > maxBytes) {
          throw new VaultHttpError(413, "payload_too_large", "Request body is too large");
        }
        parsed = JSON.parse(raw);
      } else {
        parsed = await req.json();
      }
    } catch (error) {
      if (error instanceof VaultHttpError) throw error;
      throw new VaultHttpError(400, "invalid_request", "Expected a JSON object");
    }
    if (!isPlainObject(parsed)) throw new VaultHttpError(400, "invalid_request", "Expected a JSON object");
    return parsed;
  }

  function listAudit(limit: number): Record<string, unknown>[] {
    return db.query(
      "SELECT id, entry_id, entry_name, action, actor, bot_id, detail, created_at FROM secret_vault_audit WHERE hub_id = ? ORDER BY id DESC LIMIT ?",
    ).all(hubId, limit) as Record<string, unknown>[];
  }

  function listLeases(): Record<string, unknown>[] {
    const rows = db.query(
      `SELECT l.*, e.name AS entry_name FROM secret_vault_leases l
       LEFT JOIN secret_vault_entries e ON e.id = l.entry_id AND e.hub_id = l.hub_id
       WHERE l.hub_id = ? ORDER BY l.id DESC LIMIT 200`,
    ).all(hubId) as Array<Record<string, unknown>>;
    return rows;
  }

  async function handleRoute(req: Request, url: URL, path: string, method: string): Promise<Response | null> {
    if (!path.startsWith("/api/vault/")) return null;

    // Operator-authenticated admin-key lifecycle routes run BEFORE
    // Vault human-auth and fail-closed preconditions so Web UI can inspect
    // status and perform initial setup when source === "none".
    try {
      if (method === "GET" && path === "/api/vault/admin-key/status") {
        return Response.json(adminKeyStatusPayload(), {
          headers: { "Cache-Control": "no-store" },
        });
      }
      if (method === "POST" && path === "/api/vault/admin-key/setup") {
        const ip = sourceIp(req);
        if (isRateLimited(ip)) {
          return Response.json({ error: "rate_limited", message: "Too many failed vault auth attempts" }, { status: 429 });
        }
        const state = getAdminKeyState();
        if (state.source === "env") {
          throw new VaultHttpError(409, "vault_admin_key_env_locked", "Vault admin key is managed by environment variable");
        }
        if (state.source === "db") {
          throw new VaultHttpError(409, "vault_admin_key_already_configured", "Vault admin key is already configured");
        }
        if (!hubToken()) {
          throw new VaultHttpError(503, "vault_unconfigured", "Vault requires HUB_TOKEN");
        }
        const masterState = inspectMasterKeyState();
        if (masterState === "invalid") {
          throw new VaultHttpError(503, "vault_unconfigured", "Vault master key format is invalid");
        }
        if (masterState === "missing" || masterState === "mismatch") {
          throw new VaultHttpError(503, "vault_key_mismatch", "Vault master key is missing or mismatched");
        }
        const body = await readJsonBody(req, VAULT_ADMIN_KEY_BODY_MAX_BYTES);
        const newKey = validateNewAdminKeyInput(body);
        const hashed = hashAdminKeyScrypt(newKey);
        const ts = nowIso();
        const inserted = db.transaction(() => {
          const res = db.run(
            `INSERT OR IGNORE INTO secret_vault_admin_keys
             (hub_id, algo, salt_b64, hash_b64, params_json, updated_at, updated_by)
             VALUES (?, ?, ?, ?, ?, ?, ?)`,
            [hubId, hashed.algo, hashed.salt_b64, hashed.hash_b64, hashed.params_json, ts, "human"],
          );
          return Number(res.changes) || 0;
        })();
        if (inserted !== 1) {
          throw new VaultHttpError(409, "vault_admin_key_already_configured", "Vault admin key is already configured");
        }
        clearFailures(ip);
        audit({ action: "admin_key_setup", actor: "human", detail: "source=db" });
        const issued = issueSessionToken();
        return Response.json(
          { ok: true, source: "db", token: issued.token, expires_at: issued.expires_at },
          { status: 201, headers: { "Cache-Control": "no-store" } },
        );
      }
      if (method === "POST" && path === "/api/vault/admin-key/change") {
        const ip = sourceIp(req);
        if (isRateLimited(ip)) {
          return Response.json({ error: "rate_limited", message: "Too many failed vault auth attempts" }, { status: 429 });
        }
        const state = getAdminKeyState();
        if (state.source === "env") {
          throw new VaultHttpError(409, "vault_admin_key_env_locked", "Vault admin key is managed by environment variable");
        }
        if (state.source === "none" || !state.dbRecord) {
          throw new VaultHttpError(409, "vault_admin_key_not_configured", "Vault admin key is not configured");
        }
        if (!hubToken()) {
          throw new VaultHttpError(503, "vault_unconfigured", "Vault requires HUB_TOKEN");
        }
        const masterState = inspectMasterKeyState();
        if (masterState === "invalid") {
          throw new VaultHttpError(503, "vault_unconfigured", "Vault master key format is invalid");
        }
        if (masterState === "missing" || masterState === "mismatch") {
          throw new VaultHttpError(503, "vault_key_mismatch", "Vault master key is missing or mismatched");
        }
        const body = await readJsonBody(req, VAULT_ADMIN_KEY_BODY_MAX_BYTES);
        const currentKey = typeof body.current_admin_key === "string" ? body.current_admin_key.trim() : "";
        if (!currentKey || currentKey.length > VAULT_ADMIN_KEY_MAX_LENGTH || !verifyAdminKeyScrypt(currentKey, state.dbRecord)) {
          recordFailure(ip);
          return Response.json(
            {
              error: "vault_human_auth_required",
              message: "Current admin key is invalid",
              admin_key_source: "db",
            },
            { status: 403 },
          );
        }
        const newKey = validateNewAdminKeyInput(body);
        if (constantTimeEqualStrings(newKey, currentKey)) {
          throw new VaultHttpError(400, "same_as_current", "New admin key must differ from current admin key");
        }
        const hashed = hashAdminKeyScrypt(newKey);
        const ts = nowIso();
        const prevHash = state.dbRecord.hash_b64;
        const updated = db.transaction(() => {
          const res = db.run(
            `UPDATE secret_vault_admin_keys
             SET algo = ?, salt_b64 = ?, hash_b64 = ?, params_json = ?, updated_at = ?, updated_by = ?
             WHERE hub_id = ? AND hash_b64 = ?`,
            [hashed.algo, hashed.salt_b64, hashed.hash_b64, hashed.params_json, ts, "human", hubId, prevHash],
          );
          return Number(res.changes) || 0;
        })();
        if (updated !== 1) {
          throw new VaultHttpError(409, "vault_admin_key_conflict", "Vault admin key was modified concurrently");
        }
        activeSessions.clear();
        clearFailures(ip);
        audit({ action: "admin_key_change", actor: "human", detail: "source=db" });
        const issued = issueSessionToken();
        return Response.json(
          { ok: true, source: "db", token: issued.token, expires_at: issued.expires_at },
          { headers: { "Cache-Control": "no-store" } },
        );
      }
    } catch (error) {
      if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
      throw error;
    }

    if (method === "POST" && path === "/api/vault/unlock") {
      const state = getAdminKeyState();
      if (state.source === "none") {
        return Response.json(
          {
            error: "vault_unconfigured",
            message: "Vault admin key is missing or too short",
            admin_key_source: "none",
          },
          { status: 503 },
        );
      }
    }

    try {
      checkPreconditions();
      resolveMasterKey();
    } catch (error) {
      if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
      throw error;
    }

    try {
      // Unlock does NOT require an existing human auth token.
      if (method === "POST" && path === "/api/vault/unlock") {
        const ip = sourceIp(req);
        if (isRateLimited(ip)) {
          return Response.json({ error: "rate_limited", message: "Too many failed vault auth attempts" }, { status: 429 });
        }
        const body = await readJsonBody(req, VAULT_ADMIN_KEY_BODY_MAX_BYTES);
        const provided = typeof body.admin_key === "string" ? body.admin_key : "";
        const adminState = getAdminKeyState();
        if (!verifyAdminKey(provided)) {
          recordFailure(ip);
          return Response.json(
            {
              error: "vault_human_auth_required",
              message: "Invalid admin_key",
              admin_key_source: adminState.source,
            },
            { status: 403 },
          );
        }
        clearFailures(ip);
        const issued = issueSessionToken();
        return Response.json({ ok: true, token: issued.token, expires_at: issued.expires_at, source: adminState.source });
      }

      // Pattern A/B bot-key routes (must run before the human auth gate).
      if (method === "POST" && path === "/api/vault/proxy-fetch") {
        const auth = requireBotAuth(req);
        if (!isBotAuth(auth)) return auth;
        const body = await readJsonBody(req);
        try {
          const result = await proxyFetch(auth, body);
          return Response.json(result);
        } catch (error) {
          if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
          throw error;
        }
      }
      if (method === "POST" && path === "/api/vault/lease-request") {
        const auth = requireBotAuth(req);
        if (!isBotAuth(auth)) return auth;
        const body = await readJsonBody(req);
        try {
          const result = requestLease(auth, body);
          return Response.json({ ok: true, approval: result.approval }, { status: 201 });
        } catch (error) {
          if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
          throw error;
        }
      }
      if (method === "POST" && path === "/api/vault/lease/redeem") {
        const auth = requireBotAuth(req);
        if (!isBotAuth(auth)) return auth;
        const body = await readJsonBody(req);
        try {
          return Response.json(redeemLease(auth, body));
        } catch (error) {
          if (error instanceof VaultHttpError) return vaultHttpErrorResponse(error);
          throw error;
        }
      }

      // All remaining /api/vault/* routes are human-admin only.
      const humanDenied = requireHumanAuth(req);
      if (humanDenied) return humanDenied;

      if (method === "GET" && path === "/api/vault/status") {
        return Response.json({
          ok: true,
          configured: true,
          unlocked: hasActiveSession() || Boolean((req.headers.get("X-Vault-Admin-Token") ?? "").trim()),
        });
      }

      if (method === "GET" && path === "/api/vault/entries") {
        const rows = db.query(
          "SELECT * FROM secret_vault_entries WHERE hub_id = ? ORDER BY id DESC LIMIT 500",
        ).all(hubId) as VaultEntryRow[];
        return Response.json({ ok: true, entries: rows.map(publicEntry) });
      }
      if (method === "POST" && path === "/api/vault/entries") {
        const body = await readJsonBody(req);
        const result = db.transaction(() => insertEntry({
          name: body.name as string,
          label: body.label as string,
          kind: typeof body.kind === "string" ? body.kind : "generic",
          service_hint: body.service_hint as string | undefined,
          allow_subdomains: body.allow_subdomains as boolean | number | undefined,
          inject_header: body.inject_header as string | undefined,
          inject_prefix: body.inject_prefix as string | undefined,
          username: body.username as string | null | undefined,
          value: body.value as string,
          allowed_bots: body.allowed_bots as string[] | undefined,
          allow_proxy: body.allow_proxy as boolean | number | undefined,
          allow_lease: body.allow_lease as boolean | number | undefined,
          created_by: "human",
        }))();
        const row = getEntryById(result.id)!;
        return Response.json({ ok: true, entry: publicEntry(row) }, { status: 201 });
      }
      const entryRoute = /^\/api\/vault\/entries\/(\d+)$/.exec(path);
      if (entryRoute && method === "PATCH") {
        const body = await readJsonBody(req);
        const row = patchEntry(Number(entryRoute[1]), body);
        return Response.json({ ok: true, entry: publicEntry(row) });
      }
      if (entryRoute && method === "DELETE") {
        deleteEntry(Number(entryRoute[1]));
        return Response.json({ ok: true });
      }

      if (method === "GET" && path === "/api/vault/bot-keys") {
        const rows = db.query(
          "SELECT * FROM secret_vault_bot_keys WHERE hub_id = ? ORDER BY id DESC LIMIT 500",
        ).all(hubId) as VaultBotKeyRow[];
        return Response.json({ ok: true, keys: rows.map(publicBotKey) });
      }
      if (method === "POST" && path === "/api/vault/bot-keys") {
        const body = await readJsonBody(req);
        const botId = typeof body.bot_id === "string" ? body.bot_id.trim() : "";
        if (!botId || botId.length > 200) {
          throw new VaultHttpError(400, "invalid_bot_id", "bot_id is required");
        }
        const labelRaw = typeof body.label === "string" ? body.label.trim() : "";
        if (!labelRaw || labelRaw.length > 120) {
          throw new VaultHttpError(400, "invalid_label", "label must be 1..120 characters");
        }
        const rawKey = `vbt_${randomBytes(32).toString("hex")}`;
        const keyHash = sha256Hex(rawKey);
        const keyPrefix = rawKey.slice(0, 12);
        const ts = nowIso();
        const inserted = db.run(
          `INSERT INTO secret_vault_bot_keys (hub_id, bot_id, label, key_prefix, key_hash, created_at)
           VALUES (?, ?, ?, ?, ?, ?)`,
          [hubId, botId, labelRaw, keyPrefix, keyHash, ts],
        );
        const id = Number(inserted.lastInsertRowid);
        const row = db.query("SELECT * FROM secret_vault_bot_keys WHERE id = ?").get(id) as VaultBotKeyRow;
        audit({
          action: "bot_key_create",
          actor: "human",
          bot_id: botId,
          entry_name: null,
          detail: JSON.stringify({ key_id: id, key_prefix: keyPrefix }),
        });
        return Response.json({ ok: true, id, key: rawKey, ...publicBotKey(row) }, { status: 201 });
      }
      const botKeyRoute = /^\/api\/vault\/bot-keys\/(\d+)$/.exec(path);
      if (botKeyRoute && method === "DELETE") {
        const id = Number(botKeyRoute[1]);
        const row = db.query(
          "SELECT * FROM secret_vault_bot_keys WHERE hub_id = ? AND id = ?",
        ).get(hubId, id) as VaultBotKeyRow | null;
        if (!row) throw new VaultHttpError(404, "vault_bot_key_not_found", "Vault bot key not found");
        const ts = nowIso();
        db.transaction(() => {
          db.run(
            "UPDATE secret_vault_bot_keys SET revoked_at = ? WHERE hub_id = ? AND id = ? AND revoked_at IS NULL",
            [ts, hubId, id],
          );
          revokeLeasesForBot(row.bot_id, ts);
        })();
        audit({
          action: "bot_key_revoke",
          actor: "human",
          bot_id: row.bot_id,
          detail: JSON.stringify({ key_id: id }),
        });
        return Response.json({ ok: true });
      }

      if (method === "GET" && path === "/api/vault/leases") {
        return Response.json({ ok: true, leases: listLeases() });
      }
      const leaseRevokeRoute = /^\/api\/vault\/leases\/(\d+)\/revoke$/.exec(path);
      if (leaseRevokeRoute && method === "POST") {
        const id = Number(leaseRevokeRoute[1]);
        const lease = db.query(
          "SELECT * FROM secret_vault_leases WHERE hub_id = ? AND id = ?",
        ).get(hubId, id) as VaultLeaseRow | null;
        if (!lease) throw new VaultHttpError(404, "vault_lease_not_found", "Vault lease not found");
        const ts = nowIso();
        const updated = db.run(
          `UPDATE secret_vault_leases SET revoked_at = ?
           WHERE hub_id = ? AND id = ? AND redeemed_at IS NULL AND revoked_at IS NULL`,
          [ts, hubId, id],
        );
        if (Number(updated.changes) !== 1) {
          throw new VaultHttpError(409, "vault_lease_gone", "Vault lease is already used or revoked");
        }
        audit({
          entry_id: lease.entry_id,
          action: "lease_revoke",
          actor: "human",
          bot_id: lease.bot_id,
          detail: JSON.stringify({ lease_id: id }),
        });
        return Response.json({ ok: true });
      }

      if (method === "GET" && path === "/api/vault/audit") {
        const requested = Number(url.searchParams.get("limit") ?? "50");
        const limit = Number.isInteger(requested) && requested > 0 ? Math.min(requested, 200) : 50;
        return Response.json({ ok: true, audit: listAudit(limit) });
      }

      return Response.json({ error: "not_found", message: "Vault route not found" }, { status: 404 });
    } catch (error) {
      if (error instanceof VaultHttpError) {
        return Response.json(
          { error: error.code, message: redactVaultText(error.message, collectSecretsForRedaction()) },
          { status: error.status },
        );
      }
      const message = error instanceof Error ? error.message : String(error);
      return Response.json(
        { error: "vault_error", message: redactVaultText(message, collectSecretsForRedaction()) },
        { status: 500 },
      );
    }
  }

  return {
    hubId,
    ensureSchema: () => ensureVaultSchema(db),
    resolveMasterKey,
    getAdminKeyState,
    inspectMasterKeyState,
    requireHumanAuth,
    requireVaultHumanAuth: requireHumanAuth,
    requireBotAuth,
    requireVaultBotAuth: requireBotAuth,
    authenticateBotKey,
    handleRoute,
    insertEntry,
    patchEntry,
    deleteEntry,
    own,
    proxyFetch,
    requestLease,
    createLeaseForApproval,
    redeemLease,
    parseLeaseMeta,
    projectLeaseMeta,
    validateVaultEntryName,
    validateVaultServiceHint,
    validateVaultInjectHeader,
    validateVaultInjectPrefix,
    collectSecretsForRedaction,
    redactKnownSecrets,
    publicEntry,
    listLeases,
  };
}

export type VaultModule = ReturnType<typeof createVaultModule>;
