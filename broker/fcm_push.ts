// Firebase Cloud Messaging (FCM) HTTP v1 sender and device-token store.
// Zero external SDKs: uses built-in node:crypto RS256 JWT signing for OAuth2
// access tokens (cached until exp - 60s) and direct fetch() to FCM HTTP v1.
// The SQLite handle is injected via FcmPushDeps so this module stays decoupled
// from broker.remote-hub.ts.

import type { Database } from "bun:sqlite";
import { createPrivateKey, createSign, type KeyObject } from "node:crypto";
import { readFileSync } from "node:fs";

import { DEFAULT_HUB_ID } from "../tenant_context";
import { RequestValidationError } from "./link_preview";

export class FcmTokenConflictError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "FcmTokenConflictError";
  }
}

export type FcmPlatform = "android" | "ios";
export type FcmPrivacyMode = "minimal" | "preview";
export type FcmPushType =
  | "message"
  | "approval"
  | "decision"
  | "task_review"
  | "schedule_escalation"
  | "incident_open"
  | "incident_resolve"
  | "test";

export interface FcmPushPayload {
  type?: FcmPushType;
  title?: string;
  body?: string;
  url?: string;
  route?: string;
  tag?: string;
  kind?: string;
  hub_id?: string;
  room_id?: string | null;
  message_id?: string | number | null;
  approval_id?: string | number | null;
  task_id?: string | number | null;
  schedule_id?: string | number | null;
  revision?: string | number | null;
}

export interface FcmSendResult {
  enabled: boolean;
  sent: number;
  failed: number;
  revoked: number;
}

export interface FcmCapabilities {
  enabled: boolean;
  project_id?: string;
  active_devices: number;
  consecutive_failures: number;
}

export interface FcmRegisterResult {
  ok: true;
  id: number;
  active_devices: number;
  privacy_mode: FcmPrivacyMode;
}

export interface FcmRevokeResult {
  ok: true;
  revoked: number;
}

export interface FcmPushDeps {
  db: Database;
  env?: Record<string, string | undefined>;
  fetchImpl?: typeof fetch;
  tokenUrl?: string;
  fcmBaseUrl?: string;
  nowMs?: () => number;
  warn?: (message: string) => void;
  retryDelaysMs?: number[];
  sleep?: (ms: number) => Promise<void>;
}

interface FcmServiceAccountConfig {
  projectId: string;
  clientEmail: string;
  privateKey: KeyObject;
}

interface FcmDeviceTokenRow {
  id: number;
  hub_id: string;
  peer_id: string;
  device_id: string;
  token: string;
  platform: FcmPlatform;
  privacy_mode: FcmPrivacyMode;
}

interface CachedAccessToken {
  accessToken: string;
  expiresAtMs: number;
}

const DEFAULT_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token";
const DEFAULT_FCM_BASE_URL = "https://fcm.googleapis.com";
const FCM_OAUTH_SCOPE = "https://www.googleapis.com/auth/firebase.messaging";
const OAUTH_EXPIRY_SAFETY_MS = 60_000;
const OAUTH_DEFAULT_TTL_SEC = 3600;
const DEFAULT_RETRY_DELAYS_MS = [1_000, 5_000, 30_000];
const DEVICE_ID_RE = /^[A-Za-z0-9._:-]+$/;
const DEVICE_ID_MAX_LEN = 128;
const TOKEN_MAX_LEN = 4096;
const PEER_ID_MAX_LEN = 128;
const APP_VERSION_MAX_LEN = 64;
const LABEL_MAX_LEN = 120;
const PREVIEW_TITLE_MAX_CHARS = 80;
const PREVIEW_BODY_MAX_CHARS = 140;

const ALLOWED_PUSH_TYPES = new Set<FcmPushType>([
  "message",
  "approval",
  "decision",
  "task_review",
  "schedule_escalation",
  "incident_open",
  "incident_resolve",
  "test",
]);

export function ensureFcmDeviceTokensSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS fcm_device_tokens (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL DEFAULT 'dashboard',
      device_id TEXT NOT NULL,
      token TEXT NOT NULL UNIQUE,
      platform TEXT NOT NULL DEFAULT 'android',
      app_version TEXT NOT NULL DEFAULT '',
      label TEXT NOT NULL DEFAULT '',
      privacy_mode TEXT NOT NULL DEFAULT 'minimal',
      revoked_at TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      last_sent_at TEXT
    )
  `);
  db.run(`
    CREATE UNIQUE INDEX IF NOT EXISTS idx_fcm_device_tokens_hub_device
      ON fcm_device_tokens(hub_id, device_id) WHERE revoked_at IS NULL
  `);
  db.run(`
    CREATE INDEX IF NOT EXISTS idx_fcm_device_tokens_hub_active
      ON fcm_device_tokens(hub_id, revoked_at)
  `);
}

function clipChars(value: string, maxChars: number): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  return Array.from(trimmed).slice(0, maxChars).join("");
}

function normalizeHubId(raw?: string): string {
  const clean = (raw ?? "").trim();
  return clean || DEFAULT_HUB_ID;
}

function normalizeOptionalId(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return "";
  const clean = String(value).trim();
  return clean;
}

function normalizeDeviceId(raw: unknown): string {
  if (typeof raw !== "string") {
    throw new RequestValidationError("device_id must be a non-empty string");
  }
  const clean = raw.trim();
  if (!clean || clean.length > DEVICE_ID_MAX_LEN || !DEVICE_ID_RE.test(clean)) {
    throw new RequestValidationError("device_id must be a non-empty safe token of at most 128 characters");
  }
  return clean;
}

function normalizeToken(raw: unknown): string {
  if (typeof raw !== "string") {
    throw new RequestValidationError("token must be a non-empty string");
  }
  const clean = raw.trim();
  if (!clean || clean.length > TOKEN_MAX_LEN || /\s/.test(clean)) {
    throw new RequestValidationError("token must be a non-empty string of at most 4096 characters with no whitespace");
  }
  return clean;
}

function normalizePlatform(raw: unknown): FcmPlatform {
  if (raw === undefined || raw === null || raw === "") return "android";
  if (raw === "android" || raw === "ios") return raw;
  throw new RequestValidationError("platform must be android or ios");
}

function normalizePrivacyMode(raw: unknown): FcmPrivacyMode {
  if (raw === undefined || raw === null || raw === "") return "minimal";
  if (raw === "minimal" || raw === "preview") return raw;
  throw new RequestValidationError("privacy_mode must be minimal or preview");
}

function deriveRoute(payload: FcmPushPayload): string {
  const explicit = typeof payload.route === "string" ? payload.route.trim() : "";
  if (explicit) return explicit;
  const rawUrl = typeof payload.url === "string" ? payload.url.trim() : "";
  if (!rawUrl) return "";
  const hashIdx = rawUrl.indexOf("#");
  if (hashIdx >= 0) {
    const hash = rawUrl.slice(hashIdx);
    if (hash.startsWith("#room=") || hash.startsWith("#object=")) return hash;
  }
  return rawUrl;
}

function resolvePushType(payload: FcmPushPayload): FcmPushType {
  if (payload.type && ALLOWED_PUSH_TYPES.has(payload.type)) return payload.type;
  switch (payload.kind) {
    case "approval":
      return "approval";
    case "decision":
      return "decision";
    case "task":
    case "task_review":
      return "task_review";
    case "schedule":
    case "schedule_escalation":
      return "schedule_escalation";
    case "incident_open":
      return "incident_open";
    case "incident_resolve":
      return "incident_resolve";
    case "test":
      return "test";
    default:
      return "message";
  }
}

function loadServiceAccountConfig(
  env: Record<string, string | undefined>,
  warn: (message: string) => void,
): FcmServiceAccountConfig | null {
  const path = (env.FCM_SERVICE_ACCOUNT_PATH ?? "").trim();
  const inlineJson = (env.FCM_SERVICE_ACCOUNT_JSON ?? "").trim();
  if (!path && !inlineJson) return null;

  let rawText = "";
  if (path) {
    try {
      rawText = readFileSync(path, "utf8");
    } catch {
      warn("[fcm] failed to read FCM_SERVICE_ACCOUNT_PATH; FCM push disabled");
      return null;
    }
  } else {
    rawText = inlineJson;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    warn("[fcm] invalid service account JSON; FCM push disabled");
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    warn("[fcm] service account payload must be an object; FCM push disabled");
    return null;
  }
  const obj = parsed as Record<string, unknown>;
  const projectId = typeof obj.project_id === "string" ? obj.project_id.trim() : "";
  const clientEmail = typeof obj.client_email === "string" ? obj.client_email.trim() : "";
  const rawPrivateKey = typeof obj.private_key === "string" ? obj.private_key.trim() : "";
  if (!projectId || !clientEmail || !rawPrivateKey) {
    warn("[fcm] service account missing required fields; FCM push disabled");
    return null;
  }
  const privateKeyPem = rawPrivateKey.includes("\n")
    ? rawPrivateKey
    : rawPrivateKey.replace(/\\n/g, "\n");
  try {
    const privateKey = createPrivateKey(privateKeyPem);
    if (privateKey.asymmetricKeyType !== "rsa") {
      warn("[fcm] service account private key must be RSA; FCM push disabled");
      return null;
    }
    return { projectId, clientEmail, privateKey };
  } catch {
    warn("[fcm] failed to parse service account private key; FCM push disabled");
    return null;
  }
}

export function buildFcmDataPayload(
  row: Pick<FcmDeviceTokenRow, "hub_id" | "privacy_mode">,
  payload: FcmPushPayload,
  sentAtIso: string,
): Record<string, string> {
  const data: Record<string, string> = {
    type: resolvePushType(payload),
    hub_id: normalizeHubId(payload.hub_id ?? row.hub_id),
    sent_at: sentAtIso,
  };
  const roomId = normalizeOptionalId(payload.room_id);
  const messageId = normalizeOptionalId(payload.message_id);
  const approvalId = normalizeOptionalId(payload.approval_id);
  const taskId = normalizeOptionalId(payload.task_id);
  const scheduleId = normalizeOptionalId(payload.schedule_id);
  const revision = normalizeOptionalId(payload.revision);
  const route = deriveRoute(payload);
  const tag = normalizeOptionalId(payload.tag);

  if (roomId) data.room_id = roomId;
  if (messageId) data.message_id = messageId;
  if (approvalId) data.approval_id = approvalId;
  if (taskId) data.task_id = taskId;
  if (scheduleId) data.schedule_id = scheduleId;
  if (revision) data.revision = revision;
  if (route) data.route = route;
  if (tag) data.tag = tag;

  // Default minimal mode omits message title/body from the FCM payload entirely.
  if (row.privacy_mode === "preview") {
    const title = typeof payload.title === "string" ? clipChars(payload.title, PREVIEW_TITLE_MAX_CHARS) : "";
    const body = typeof payload.body === "string" ? clipChars(payload.body, PREVIEW_BODY_MAX_CHARS) : "";
    if (title) data.title = title;
    if (body) data.body = body;
  }
  return data;
}

export function shouldRevokeTokenFromFcmError(status: number, bodyText: string): boolean {
  if (!bodyText) return false;
  let parsed: unknown;
  try {
    parsed = JSON.parse(bodyText);
  } catch {
    return false;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return false;
  const err = (parsed as Record<string, unknown>).error;
  if (!err || typeof err !== "object" || Array.isArray(err)) return false;
  const errObj = err as Record<string, unknown>;
  const errStatus = typeof errObj.status === "string" ? errObj.status.toUpperCase() : "";
  const errMessage = typeof errObj.message === "string" ? errObj.message.toLowerCase() : "";

  if (errStatus === "UNREGISTERED" || errStatus === "NOT_FOUND") return true;

  if (Array.isArray(errObj.details)) {
    for (const detail of errObj.details) {
      if (!detail || typeof detail !== "object" || Array.isArray(detail)) continue;
      const code = typeof (detail as Record<string, unknown>).errorCode === "string"
        ? String((detail as Record<string, unknown>).errorCode).toUpperCase()
        : "";
      if (code === "UNREGISTERED" || code === "SENDER_ID_MISMATCH") return true;
    }
  }

  if (status === 400 || errStatus === "INVALID_ARGUMENT") {
    if (
      errMessage.includes("registration token") ||
      errMessage.includes("not a valid fcm") ||
      errMessage.includes("invalid registration") ||
      errMessage.includes("invalid token")
    ) {
      return true;
    }
  }
  return false;
}

function isTransientFcmStatus(status: number): boolean {
  return status === 429 || status >= 500;
}

function extractFcmErrorCode(bodyText: string): string {
  if (!bodyText) return "";
  try {
    const parsed = JSON.parse(bodyText);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "";
    const err = (parsed as Record<string, unknown>).error;
    if (!err || typeof err !== "object" || Array.isArray(err)) return "";
    const errObj = err as Record<string, unknown>;
    if (Array.isArray(errObj.details)) {
      for (const detail of errObj.details) {
        if (!detail || typeof detail !== "object" || Array.isArray(detail)) continue;
        const code = (detail as Record<string, unknown>).errorCode;
        if (typeof code === "string" && /^[A-Z0-9_]+$/.test(code)) return code;
      }
    }
    if (typeof errObj.status === "string" && /^[A-Z0-9_]+$/.test(errObj.status)) return errObj.status;
  } catch {
    return "";
  }
  return "";
}

class OAuthExchangeError extends Error {
  readonly transient: boolean;
  readonly status?: number;

  constructor(message: string, transient: boolean, status?: number) {
    super(message);
    this.name = "OAuthExchangeError";
    this.transient = transient;
    this.status = status;
  }
}

export function createFcmPushModule(deps: FcmPushDeps) {
  const { db } = deps;
  const env = deps.env ?? process.env;
  const fetchImpl = deps.fetchImpl ?? fetch;
  const tokenUrl = (deps.tokenUrl ?? DEFAULT_OAUTH_TOKEN_URL).trim();
  const fcmBaseUrl = (deps.fcmBaseUrl ?? DEFAULT_FCM_BASE_URL).trim().replace(/\/+$/, "");
  const nowMs = deps.nowMs ?? (() => Date.now());
  const warn = deps.warn ?? ((msg: string) => console.warn(msg));
  const retryDelaysMs = deps.retryDelaysMs ?? DEFAULT_RETRY_DELAYS_MS;
  const sleep = deps.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));

  ensureFcmDeviceTokensSchema(db);

  const config = loadServiceAccountConfig(env, warn);
  let cachedAccessToken: CachedAccessToken | null = null;
  let inFlightTokenPromise: Promise<string> | null = null;
  let consecutiveFailures = 0;

  function isEnabled(): boolean {
    return config !== null;
  }

  function createOAuthJwtAssertion(cfg: FcmServiceAccountConfig, issuedAtSec: number): string {
    const header = Buffer.from(JSON.stringify({ alg: "RS256", typ: "JWT" })).toString("base64url");
    const claims = Buffer.from(JSON.stringify({
      iss: cfg.clientEmail,
      scope: FCM_OAUTH_SCOPE,
      aud: tokenUrl,
      iat: issuedAtSec,
      exp: issuedAtSec + OAUTH_DEFAULT_TTL_SEC,
    })).toString("base64url");
    const signingInput = `${header}.${claims}`;
    const signature = createSign("RSA-SHA256")
      .update(signingInput)
      .sign(cfg.privateKey)
      .toString("base64url");
    return `${signingInput}.${signature}`;
  }

  async function getAccessToken(): Promise<string> {
    if (!config) {
      throw new Error("FCM is disabled");
    }
    const currentMs = nowMs();
    if (cachedAccessToken && currentMs < cachedAccessToken.expiresAtMs - OAUTH_EXPIRY_SAFETY_MS) {
      return cachedAccessToken.accessToken;
    }
    if (inFlightTokenPromise) return inFlightTokenPromise;

    inFlightTokenPromise = (async () => {
      try {
        const issuedAtSec = Math.floor(nowMs() / 1000);
        const assertion = createOAuthJwtAssertion(config, issuedAtSec);
        const form = new URLSearchParams({
          grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer",
          assertion,
        });
        let resp: Response;
        try {
          resp = await fetchImpl(tokenUrl, {
            method: "POST",
            signal: AbortSignal.timeout(10_000),
            headers: {
              "Content-Type": "application/x-www-form-urlencoded",
            },
            body: form.toString(),
          });
        } catch {
          throw new OAuthExchangeError("FCM OAuth token exchange network error", true);
        }
        if (!resp.ok) {
          throw new OAuthExchangeError(
            `FCM OAuth token exchange failed (HTTP ${resp.status})`,
            isTransientFcmStatus(resp.status),
            resp.status,
          );
        }
        const json = await resp.json() as Record<string, unknown>;
        const accessToken = typeof json.access_token === "string" ? json.access_token.trim() : "";
        if (!accessToken) {
          throw new OAuthExchangeError("FCM OAuth token exchange returned empty access_token", false);
        }
        const expiresInRaw = Number(json.expires_in);
        const expiresInSec = Number.isFinite(expiresInRaw) && expiresInRaw > 0
          ? expiresInRaw
          : OAUTH_DEFAULT_TTL_SEC;
        cachedAccessToken = {
          accessToken,
          expiresAtMs: nowMs() + expiresInSec * 1000,
        };
        return accessToken;
      } finally {
        inFlightTokenPromise = null;
      }
    })();

    return inFlightTokenPromise;
  }

  async function getAccessTokenWithRetry(): Promise<string> {
    let retryIdx = 0;
    while (true) {
      try {
        return await getAccessToken();
      } catch (err) {
        const transient = err instanceof OAuthExchangeError ? err.transient : true;
        if (transient && retryIdx < retryDelaysMs.length) {
          await sleep(retryDelaysMs[retryIdx]);
          retryIdx += 1;
          continue;
        }
        const statusInfo = err instanceof OAuthExchangeError && err.status !== undefined
          ? `status=${err.status}`
          : "error=network";
        warn(`[fcm] OAuth2 token exchange failed after ${retryIdx + 1} attempts (${statusInfo})`);
        throw err;
      }
    }
  }

  function countActiveDevices(hubId?: string): number {
    const cleanHubId = normalizeHubId(hubId);
    const row = db.query(
      "SELECT COUNT(*) AS n FROM fcm_device_tokens WHERE hub_id = ? AND revoked_at IS NULL",
    ).get(cleanHubId) as { n: number } | null;
    return Number(row?.n ?? 0) || 0;
  }

  function capabilities(hubId?: string): FcmCapabilities {
    const active_devices = countActiveDevices(hubId);
    if (!config) {
      return { enabled: false, active_devices, consecutive_failures: consecutiveFailures };
    }
    return {
      enabled: true,
      project_id: config.projectId,
      active_devices,
      consecutive_failures: consecutiveFailures,
    };
  }

  const registerTokenTx = db.transaction((params: {
    hubId: string;
    peerId: string;
    deviceId: string;
    token: string;
    platform: FcmPlatform;
    appVersion: string;
    label: string;
    privacyMode: FcmPrivacyMode;
    nowIso: string;
  }): FcmRegisterResult => {
    const existing = db.query(
      "SELECT id, hub_id, revoked_at FROM fcm_device_tokens WHERE token = ?",
    ).get(params.token) as { id: number; hub_id: string; revoked_at: string | null } | null;
    if (existing && existing.revoked_at === null && existing.hub_id !== params.hubId) {
      throw new FcmTokenConflictError("FCM token is already registered to another hub");
    }
    // Soft-revoke any older active token for this (hub_id, device_id) before
    // upserting by token so the unique partial index is never violated.
    db.run(
      `UPDATE fcm_device_tokens
          SET revoked_at = ?, updated_at = ?
        WHERE hub_id = ? AND device_id = ? AND revoked_at IS NULL AND token != ?`,
      [params.nowIso, params.nowIso, params.hubId, params.deviceId, params.token],
    );
    const upsertResult = db.run(
      `INSERT INTO fcm_device_tokens (
         hub_id, peer_id, device_id, token, platform, app_version, label,
         privacy_mode, revoked_at, created_at, updated_at
       )
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
       ON CONFLICT(token) DO UPDATE SET
         hub_id = excluded.hub_id,
         peer_id = excluded.peer_id,
         device_id = excluded.device_id,
         platform = excluded.platform,
         app_version = excluded.app_version,
         label = excluded.label,
         privacy_mode = excluded.privacy_mode,
         revoked_at = NULL,
         last_sent_at = CASE
           WHEN fcm_device_tokens.hub_id != excluded.hub_id
             OR fcm_device_tokens.device_id != excluded.device_id
             OR fcm_device_tokens.revoked_at IS NOT NULL
           THEN NULL
           ELSE fcm_device_tokens.last_sent_at
         END,
         updated_at = excluded.updated_at
       WHERE fcm_device_tokens.hub_id = excluded.hub_id
          OR fcm_device_tokens.revoked_at IS NOT NULL`,
      [
        params.hubId,
        params.peerId,
        params.deviceId,
        params.token,
        params.platform,
        params.appVersion,
        params.label,
        params.privacyMode,
        params.nowIso,
        params.nowIso,
      ],
    );
    if (Number(upsertResult.changes ?? 0) === 0) {
      throw new FcmTokenConflictError("FCM token is already registered to another hub");
    }
    const idRow = db.query("SELECT id FROM fcm_device_tokens WHERE token = ?").get(params.token) as { id: number };
    const activeRow = db.query(
      "SELECT COUNT(*) AS n FROM fcm_device_tokens WHERE hub_id = ? AND revoked_at IS NULL",
    ).get(params.hubId) as { n: number };
    return {
      ok: true,
      id: Number(idRow.id),
      active_devices: Number(activeRow.n ?? 0) || 0,
      privacy_mode: params.privacyMode,
    };
  });

  function registerToken(hubId: string, body: Record<string, unknown>): FcmRegisterResult {
    const cleanHubId = normalizeHubId(hubId);
    const deviceId = normalizeDeviceId(body.device_id);
    const token = normalizeToken(body.token);
    const platform = normalizePlatform(body.platform);
    const privacyMode = normalizePrivacyMode(body.privacy_mode);
    const peerId = typeof body.peer_id === "string" && body.peer_id.trim()
      ? body.peer_id.trim().slice(0, PEER_ID_MAX_LEN)
      : "dashboard";
    const appVersion = typeof body.app_version === "string"
      ? body.app_version.trim().slice(0, APP_VERSION_MAX_LEN)
      : "";
    const label = typeof body.label === "string"
      ? body.label.trim().slice(0, LABEL_MAX_LEN)
      : "";
    const nowIso = new Date(nowMs()).toISOString();
    return registerTokenTx({
      hubId: cleanHubId,
      peerId,
      deviceId,
      token,
      platform,
      appVersion,
      label,
      privacyMode,
      nowIso,
    });
  }

  function revokeToken(
    hubId: string,
    input: { device_id?: unknown; token?: unknown },
  ): FcmRevokeResult {
    const cleanHubId = normalizeHubId(hubId);
    const hasDeviceId = input.device_id !== undefined && input.device_id !== null && String(input.device_id).trim() !== "";
    const hasToken = input.token !== undefined && input.token !== null && String(input.token).trim() !== "";
    if (!hasDeviceId && !hasToken) {
      throw new RequestValidationError("device_id or token is required");
    }
    const deviceId = hasDeviceId ? normalizeDeviceId(input.device_id) : "";
    const token = hasToken ? normalizeToken(input.token) : "";
    const nowIso = new Date(nowMs()).toISOString();

    let result;
    if (deviceId && token) {
      result = db.run(
        `UPDATE fcm_device_tokens
            SET revoked_at = ?, updated_at = ?
          WHERE hub_id = ? AND revoked_at IS NULL AND (device_id = ? OR token = ?)`,
        [nowIso, nowIso, cleanHubId, deviceId, token],
      );
    } else if (deviceId) {
      result = db.run(
        `UPDATE fcm_device_tokens
            SET revoked_at = ?, updated_at = ?
          WHERE hub_id = ? AND revoked_at IS NULL AND device_id = ?`,
        [nowIso, nowIso, cleanHubId, deviceId],
      );
    } else {
      result = db.run(
        `UPDATE fcm_device_tokens
            SET revoked_at = ?, updated_at = ?
          WHERE hub_id = ? AND revoked_at IS NULL AND token = ?`,
        [nowIso, nowIso, cleanHubId, token],
      );
    }
    return { ok: true, revoked: Number(result.changes ?? 0) };
  }

  async function sendToAll(
    payload: FcmPushPayload,
    opts?: { hubId?: string; deviceId?: string },
  ): Promise<FcmSendResult> {
    const hubId = normalizeHubId(opts?.hubId ?? payload.hub_id);
    const deviceId = typeof opts?.deviceId === "string" && opts.deviceId.trim()
      ? normalizeDeviceId(opts.deviceId)
      : "";
    if (!config) {
      return { enabled: false, sent: 0, failed: 0, revoked: 0 };
    }

    const rows = (deviceId
      ? db.query(
          `SELECT id, hub_id, peer_id, device_id, token, platform, privacy_mode
             FROM fcm_device_tokens
            WHERE hub_id = ? AND device_id = ? AND revoked_at IS NULL`,
        ).all(hubId, deviceId)
      : db.query(
          `SELECT id, hub_id, peer_id, device_id, token, platform, privacy_mode
             FROM fcm_device_tokens
            WHERE hub_id = ? AND revoked_at IS NULL`,
        ).all(hubId)) as FcmDeviceTokenRow[];

    if (!rows.length) {
      return { enabled: true, sent: 0, failed: 0, revoked: 0 };
    }

    let accessToken: string;
    try {
      accessToken = await getAccessTokenWithRetry();
    } catch {
      consecutiveFailures += 1;
      return { enabled: true, sent: 0, failed: rows.length, revoked: 0 };
    }

    const endpoint = `${fcmBaseUrl}/v1/projects/${encodeURIComponent(config.projectId)}/messages:send`;
    const sentAtIso = new Date(nowMs()).toISOString();
    let sent = 0;
    let failed = 0;
    let revoked = 0;

    await Promise.all(rows.map(async (row) => {
      const data = buildFcmDataPayload(row, { ...payload, hub_id: hubId }, sentAtIso);
      const bodyJson = JSON.stringify({
        message: {
          token: row.token,
          data,
          android: {
            priority: "HIGH",
          },
        },
      });
      let rowAccessToken = accessToken;
      let refreshed401 = false;
      let retryIdx = 0;

      while (true) {
        try {
          const resp = await fetchImpl(endpoint, {
            method: "POST",
            signal: AbortSignal.timeout(10_000),
            headers: {
              "Authorization": `Bearer ${rowAccessToken}`,
              "Content-Type": "application/json",
            },
            body: bodyJson,
          });
          const updateIso = new Date(nowMs()).toISOString();
          if (resp.ok) {
            db.run(
              "UPDATE fcm_device_tokens SET last_sent_at = ?, updated_at = ? WHERE id = ?",
              [updateIso, updateIso, row.id],
            );
            sent += 1;
            consecutiveFailures = 0;
            return;
          }
          if (resp.status === 401) {
            if (cachedAccessToken?.accessToken === rowAccessToken) {
              cachedAccessToken = null;
            }
            if (!refreshed401) {
              refreshed401 = true;
              try {
                rowAccessToken = await getAccessTokenWithRetry();
              } catch {
                failed += 1;
                consecutiveFailures += 1;
                return;
              }
              continue;
            }
            warn("[fcm] send failed (status=401 after token refresh)");
            failed += 1;
            consecutiveFailures += 1;
            return;
          }
          const errText = await resp.text().catch(() => "");
          if (shouldRevokeTokenFromFcmError(resp.status, errText)) {
            db.run(
              "UPDATE fcm_device_tokens SET revoked_at = ?, updated_at = ? WHERE id = ? AND revoked_at IS NULL",
              [updateIso, updateIso, row.id],
            );
            revoked += 1;
            return;
          }
          if (isTransientFcmStatus(resp.status) && retryIdx < retryDelaysMs.length) {
            await sleep(retryDelaysMs[retryIdx]);
            retryIdx += 1;
            continue;
          }
          const errCode = extractFcmErrorCode(errText);
          const detail = errCode ? `status=${resp.status}, errorCode=${errCode}` : `status=${resp.status}`;
          warn(`[fcm] send failed after ${retryIdx + 1} attempts (${detail})`);
          failed += 1;
          consecutiveFailures += 1;
          return;
        } catch {
          if (retryIdx < retryDelaysMs.length) {
            await sleep(retryDelaysMs[retryIdx]);
            retryIdx += 1;
            continue;
          }
          warn(`[fcm] send failed after ${retryIdx + 1} attempts (error=network)`);
          failed += 1;
          consecutiveFailures += 1;
          return;
        }
      }
    }));

    return { enabled: true, sent, failed, revoked };
  }

  return {
    isEnabled,
    countActiveDevices,
    capabilities,
    registerToken,
    revokeToken,
    sendToAll,
  };
}

export type FcmPushModule = ReturnType<typeof createFcmPushModule>;
